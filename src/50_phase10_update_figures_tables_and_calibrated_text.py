#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 10 — Script 50: Calibrate Terminology & Modesty Across Figures, Tables,
Main Text, Methods, SI, and Cover Letter; Fix Supplementary Table 9 (Zero
Repeated MC Cells); Re-Render Modified Figures (pad_inches=0.08); Refresh
Source_Data.xlsx (0 NaNs).

STRICT ISOLATION, ORTHOGONALITY & HARDWARE SAFETY:
  - ZERO access to /mnt/e/smm_drought_nc
  - STRICTLY READ-ONLY on /mnt/e/nw_green_blue_rewetting
  - assert_safe_write() on every write
  - ZERO biological/canopy/LAI/GPP/SIF/NIRv/ET-partitioning tokens anywhere
  - OMP_NUM_THREADS=4, OPENBLAS_NUM_THREADS=4, MKL_NUM_THREADS=4, n_jobs=1
"""

from __future__ import annotations

import os
for _ek in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ[_ek] = "4"

import argparse
import gc
import json
import re
import subprocess
import time
from pathlib import Path
from typing import List

import openpyxl
import pandas as pd

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]
PYTHON_BIN = "/home/hong1233718/miniconda3/envs/ncc_whiplash/bin/python"

MS_DIR = WORKSPACE_ROOT / "manuscript"
TAB_DIR = MS_DIR / "tables"
P8_DIR = WORKSPACE_ROOT / "outputs" / "phase8_overhaul"
P10_DIR = WORKSPACE_ROOT / "outputs" / "phase10_final"
SRC_DIR = WORKSPACE_ROOT / "src"


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Write forbidden: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Outside workspace: {res}")
    return res


def replace_exact(text: str, old: str, new: str, label: str) -> str:
    if new in text:
        return text  # 100% idempotent even when `old` is a substring of `new`
    if old not in text:
        raise ValueError(f"[replace_exact FAILED] Missing expected snippet ({label}): {old[:120]!r}")
    return text.replace(old, new, 1)


def patch_figure_scripts() -> None:
    print(">>> [Script 50 Step 1] Patching src/44 & src/45 terminology, thread caps, pad_inches=0.08 & Source_Data tabs ...")

    # --- Patch src/44_phase9_render_6_map_led_main_figures.py ---
    p44 = SRC_DIR / "44_phase9_render_6_map_led_main_figures.py"
    t44 = p44.read_text(encoding="utf-8")

    # Enforce thread limits at top
    if 'os.environ["OMP_NUM_THREADS"]' not in t44 and "OMP_NUM_THREADS" not in t44:
        t44 = replace_exact(
            t44,
            "from __future__ import annotations\n",
            'from __future__ import annotations\n\nimport os\nfor _ek in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):\n    os.environ[_ek] = "4"\n',
            "src44_threads",
        )

    # pad_inches=0.08
    t44 = t44.replace('bbox_inches="tight", pad_inches=0.10', 'bbox_inches="tight", pad_inches=0.08')

    # Fig. 2 calibrated terminology: Residual GWSA estimate (GWSA_res) & Non-overlapping 3x3 blocks
    t44 = replace_exact(
        t44,
        '("beta_gwsa_eb", "b", "Isolated GWSA (TWSA−SMSA−SWEA−SWSA)"),',
        '("beta_gwsa_eb", "b", r"Residual GWSA estimate ($\mathrm{GWSA}_{\mathrm{res}}$)"),',
        "fig2b_title",
    )
    t44 = replace_exact(
        t44,
        'ax_c.set_title("Non-overlapping 3°×3° grid blocks", fontsize=6.9, pad=4)',
        'ax_c.set_title("Non-overlapping 3°×3° blocks", fontsize=6.5, pad=4)',
        "fig2c_title_polish",
    )
    t44 = replace_exact(
        t44,
        'ax_c.text(0.03, yi + 0.14, ptxt, fontsize=5.3, color=col, fontweight="bold")',
        'ax_c.text(0.03, yi + (0.21 if yi == 0 else 0.14), ptxt, fontsize=5.3, color=col, fontweight="bold")',
        "fig2c_ptxt_y",
    )
    t44 = replace_exact(
        t44,
        '("3-Ctr GWSA", "beta_gwsa_eb", MORANDI["terracotta"], "P=0.0005"),',
        '(r"3-Ctr $\mathrm{GWSA}_{\mathrm{res}}$", "beta_gwsa_eb", MORANDI["terracotta"], "P=0.0005"),',
        "fig2c_gwsa_lbl",
    )
    t44 = replace_exact(
        t44,
        'label="GWSA" if yi == ym[0] else None',
        'label=r"$\mathrm{GWSA}_{\mathrm{res}}$" if yi == ym[0] else None',
        "fig2d_gwsa_lbl",
    )
    t44 = replace_exact(
        t44,
        '("Soaking", MORANDI["navy"], "o", "Soak TWSA", "Soak GWSA"),',
        '("Soaking", MORANDI["navy"], "o", "Soak TWSA", r"Soak $\mathrm{GWSA}_{\mathrm{res}}$"),',
        "fig2e_soak_lbl",
    )
    t44 = replace_exact(
        t44,
        '("Whiplash", MORANDI["terracotta"], "s", "Whip TWSA", "Whip GWSA"),',
        '("Whiplash", MORANDI["terracotta"], "s", "Whip TWSA", r"Whip $\mathrm{GWSA}_{\mathrm{res}}$"),',
        "fig2e_whip_lbl",
    )

    # Fig. 3 calibrated terminology: low-irrigation reference (ire <= 5%)
    t44 = replace_exact(
        t44,
        'ax_a2.set_title("CONUS unpumped wells (ire ≤ 5%)", fontsize=7.3, pad=4)',
        'ax_a2.set_title("CONUS low-irr. ref. wells (ire ≤ 5%)", fontsize=7.0, pad=4)',
        "fig3a2_title",
    )
    t44 = replace_exact(
        t44,
        '("Unpumped\\n(ire≤5%)", 2.96, 1.42, MORANDI["navy"], "P=0.043"),',
        '("Low-irr. ref.\\n(ire≤5%)", 2.96, 1.42, MORANDI["navy"], "P=0.043"),',
        "fig3d_lbl",
    )
    assert_safe_write(p44).write_text(t44, encoding="utf-8")

    # --- Patch src/45_phase9_render_map_rich_ed_and_bugfree_si_figures.py ---
    p45 = SRC_DIR / "45_phase9_render_map_rich_ed_and_bugfree_si_figures.py"
    t45 = p45.read_text(encoding="utf-8")

    if 'OMP_NUM_THREADS' not in t45:
        t45 = replace_exact(
            t45,
            "from __future__ import annotations\n",
            'from __future__ import annotations\n\nimport os\nfor _ek in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):\n    os.environ[_ek] = "4"\n',
            "src45_threads",
        )

    t45 = t45.replace('bbox_inches="tight", pad_inches=0.10', 'bbox_inches="tight", pad_inches=0.08')

    # ED_Fig5 calibrated labels: non-overlapping 3x3 grid blocks, Residual GWSA_res, 196->194->192 funnel
    t45 = replace_exact(
        t45,
        '("beta_twsa_eb", "a", "3°×3° blocks: TWSA retention"),',
        '("beta_twsa_eb", "a", "Non-overlapping 3°×3° blocks: TWSA"),',
        "ed5a_title",
    )
    t45 = replace_exact(
        t45,
        '("beta_gwsa_eb", "b", "3°×3° blocks: GWSA retention"),',
        '("beta_gwsa_eb", "b", r"Non-overlapping 3°×3° blocks: $\mathrm{GWSA}_{\mathrm{res}}$"),',
        "ed5b_title",
    )
    t45 = replace_exact(
        t45,
        '("Macro ≥100k km² (194/196, 5° cl., GWSA_res)", "Panel_G1_MacroBasins_ge_100000km2", "GWSA_CPC_Full2024_3Center", "12m", "gini_mo_local"),',
        '(r"Macro ≥100k km² (194/196, 5° $\mathrm{GWSA}_{\mathrm{res}}$)", "Panel_G1_MacroBasins_ge_100000km2", "GWSA_CPC_Full2024_3Center", "12m", "gini_mo_local"),',
        "ed5c_194_sub",
    )
    t45 = replace_exact(
        t45,
        '("Macro ≥100k km² (192/196, ERA5 GWSA_res)", "Panel_G1_MacroBasins_ge_100000km2", "GWSA_ERA5_4Layer_3Center", "1m", "c_mo_local"),',
        '(r"Macro ≥100k km² (192/196, ERA5 $\mathrm{GWSA}_{\mathrm{res}}$)", "Panel_G1_MacroBasins_ge_100000km2", "GWSA_ERA5_4Layer_3Center", "1m", "c_mo_local"),',
        "ed5c_192_sub",
    )
    t45 = replace_exact(
        t45,
        '("3°×3° Blocks (10° clusters TWSA)", "Blocks_3x3deg_10degCluster", "TWSA_3Center_Ensemble", "12m", "gini_mo_local"),',
        '("Non-overlap 3°×3° (10° TWSA)", "Blocks_3x3deg_10degCluster", "TWSA_3Center_Ensemble", "12m", "gini_mo_local"),',
        "ed5c_blk_twsa10",
    )
    t45 = replace_exact(
        t45,
        '("Non-overlap 3°×3° (10° GWSA_res)", "Blocks_3x3deg_10degCluster", "GWSA_CPC_Full2024_3Center", "12m", "gini_mo_local"),',
        '(r"Non-overlap 3°×3° (10° $\mathrm{GWSA}_{\mathrm{res}}$)", "Blocks_3x3deg_10degCluster", "GWSA_CPC_Full2024_3Center", "12m", "gini_mo_local"),',
        "ed5c_blk_gwsa_sub",
    )
    t45 = replace_exact(
        t45,
        'ax_c.set_title("Spatial footprint, cluster-scale & physical-storage isolation invariance", fontsize=7.5)',
        'ax_c.set_title(r"Spatial footprint, cluster-scale & residual $\mathrm{GWSA}_{\mathrm{res}}$ invariance (196→194→192 funnel)", fontsize=7.2)',
        "ed5c_title",
    )

    # Add Phase 10 accounting/closure tabs to build_source_data_v4()
    if "P10_Sobol_Swings" not in t45:
        t45 = replace_exact(
            t45,
            '        ("ED8_GWL_Constrained", pd.read_csv(P8_DIR / "phase8b_constrained_metrics_no_cap_no_who.csv")),\n    ]',
            '        ("ED8_GWL_Constrained", pd.read_csv(P8_DIR / "phase8b_constrained_metrics_no_cap_no_who.csv")),\n'
            '        ("P10_GRACE_ErrProp_IVW", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase10_final" / "phase10_grace_residual_error_propagation.csv")),\n'
            '        ("P10_CMIP6_Unclamped", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase10_final" / "phase10_cmip6_unclamped_mrros_audit.csv")),\n'
            '        ("P10_WMO_DistDecay", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase10_final" / "phase10_wmo_distance_decay_audit.csv")),\n'
            '        ("P10_Strict_68d_Sep", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase10_final" / "phase10_strict_68day_separation_audit.csv")),\n'
            '        ("P10_Sobol_Swings", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase10_final" / "phase10_sobol_conditional_swings.csv")),\n'
            '    ]',
            "src45_source_data_p10",
        )
    assert_safe_write(p45).write_text(t45, encoding="utf-8")
    print("    [OK] Patched src/44 & src/45 cleanly.")


def update_tables_latex() -> None:
    print(">>> [Script 50 Step 2] Updating Supplementary Tables 1-9 (fixing Table S9) & Extended Data Table 1 ...")

    # --- 1. Extended Data Table 1 ---
    ed_p = TAB_DIR / "ed_table1_master_v4_summary.tex"
    ed = ed_p.read_text(encoding="utf-8")
    ed = replace_exact(
        ed,
        r"5. Recovery lag \& USDM & 5,199 rivers; 1,385 ref. wells & Unfiltered recovery lag ($<P_{25}$) \& unpumped USDM FE & Rivers $+4.78$\,d; Wells $+11.78$\,d; USDM $+0.118$ ($+2.09$) & $0.0005$ / $0.0205$ / $0.043$ & USDM $q=0.060$ \\",
        r"5. Recovery lag \& USDM & 5,199 rivers; 1,385 low-irr. wells & Unfiltered recovery lag ($<P_{25}$) \& low-irr. ($\mathrm{ire}\leq 5\%$) USDM FE & Rivers $+4.78$\,d; Wells $+11.78$\,d; USDM $+0.118$ ($+2.09$) & $0.0005$ / $0.0205$ / $0.043$ & $\mathrm{ire}=0\%$ $+5.17$\,pp ($P_{\mathrm{wild}}=0.092$) \\",
        "ed_tab_row5",
    )
    ed = replace_exact(
        ed,
        r"6. GRACE $\sim 300$-km footprint & 196 macro-basins; 1,454 $3^\circ$ blk & 3-center (CSR, JPL, GSFC) TWSA \& physical GWSA & Macro TWSA $-0.839$; GWSA $-0.832$; $3^\circ$ GWSA $-1.085$ & $0.0035$ / $0.0020$ / $0.0005$ & All 3 centers $P_{\mathrm{wild}}<0.05$ \\",
        r"6. GRACE $\sim 300$-km footprint & 196$\rightarrow$194$\rightarrow$192 macro; 1,454 $3^\circ$ blk & 3-center TWSA \& residual $\mathrm{GWSA}_{\mathrm{res}}$ (IVW error-prop.) & Macro TWSA $-0.839$; $\mathrm{GWSA}_{\mathrm{res}}$ $-0.832$; $3^\circ$ $-1.085$ (IVW $-0.468$) & $0.0035$ / $0.0020$ / $0.0005$ & Multi-LSM $3^\circ$ IVW $P_{\mathrm{wild}}=0.0005$ \\",
        "ed_tab_row6",
    )
    ed = replace_exact(
        ed,
        r"8. CMIP6 Lmon-free daily & 11 ESMs + 3 native Eday & Direct \texttt{day/mrro} (LH/EK/low) \& ESGF \texttt{Eday/mrros} & 1/11 ($y_{\mathrm{qlow}}$), 2/11 (LH/EK), 0/3 native \texttt{mrro}$-$\texttt{mrros} sig. & vs Obs. $P_{\mathrm{wild}}\leq 0.041$ & $N_{\mathrm{wet}}=10.0\text{--}11.0$\,d drizzle \\",
        r"8. CMIP6 Lmon-free daily & 11 ESMs + 3 native Eday & Direct \texttt{day/mrro} (LH/EK/low) \& unclamped \texttt{mrro}$-$\texttt{mrros} & 1/11 ($y_{\mathrm{qlow}}$), 2/11 (LH/EK), 0/3 unclamped \texttt{mrro}$-$\texttt{mrros} sig. & vs Obs. $P_{\mathrm{wild}}\leq 0.041$ & $\leq 2.79\%$ spell-days \texttt{mrros}$>$\texttt{mrro} \\",
        "ed_tab_row8",
    )
    assert_safe_write(ed_p).write_text(ed, encoding="utf-8")

    # --- 2. Supplementary Tables S1 to S9 ---
    si_p = TAB_DIR / "supp_tables_s1_to_s9.tex"
    st = si_p.read_text(encoding="utf-8")

    # Table S1 footnote: independent -> non-overlapping grid blocks + 196->194->192 funnel
    st = replace_exact(
        st,
        r"1,454 independent $3^\circ\times 3^\circ$ blocks.",
        r"1,454 non-overlapping $3^\circ\times 3^\circ$ grid blocks (macro-basin sample funnel: 196 geometric $\geq 100{,}000\,\mathrm{km}^2 \rightarrow 194$ non-singleton FE in CPC 2002--2024 $\rightarrow 192$ non-singleton FE in ERA5 4-layer 2002--2022).",
        "s1_footnote",
    )

    # Table S2 caption: mention strict >=68-day zero-overlap verification & ResOpsUS cluster note
    st = replace_exact(
        st,
        r"Two-sided $P_{\mathrm{wild}}$ values derive from 2,000-replication Rademacher wild cluster bootstrap across $5^\circ\times 5^\circ$ clusters.",
        r"Two-sided $P_{\mathrm{wild}}$ values derive from 2,000-replication Rademacher wild cluster bootstrap across $5^\circ\times 5^\circ$ clusters. Strict $\geq 68$-day zero-overlap declustering confirms Quiet river low-flow attenuation through $[t+25,t+34]$ ($t=-2.56$, $P_{\mathrm{wild}}=0.014$), $[t+35,t+45]$ ($t=-4.25$, $P_{\mathrm{wild}}=0.001$), and $[t+46,t+60]$ ($t=-5.53$, $P_{\mathrm{wild}}=0.001$) and Unfiltered borehole attenuation through $[t+25,t+34]$ ($t=-2.19$, $P_{\mathrm{wild}}=0.020$) and $[t+35,t+45]$ ($t=-2.09$, $P_{\mathrm{wild}}=0.030$). For ResOpsUS multi-year dams, dam-level clustering (87 dams) yields $P_{\mathrm{wild}}=0.0705$ (outflow) and $0.0935$ (capture).",
        "s2_caption",
    )

    # Table S3: unpumped -> low-irrigation reference
    st = replace_exact(
        st,
        r"CONUS Unpumped Upland $\geq 5$\,m, ire$\leq 5\%$",
        r"CONUS Low-Irr. Ref. Upland $\geq 5$\,m, $\mathrm{ire}\leq 5\%$",
        "s3_unpumped",
    )

    # Table S4 caption: add WMO distance decay summary
    st = replace_exact(
        st,
        r"to 6--24\,h synoptic saturation/interflow shunting in extreme deluges ($\geq P_{92}$).}",
        r"to 6--24\,h synoptic saturation/interflow shunting in extreme deluges ($\geq P_{92}$). Collocation-distance stratification of WMO 1-h gauges ($\leq 10$, $\leq 20$, $\leq 35$\,km) shows modest convective rank decay ($\rho = 0.216 \rightarrow 0.201$ in rivers; $0.358 \rightarrow 0.323$ in boreholes) with consistently negative 3-h burst attenuation across all radii (rivers $\leq 10$\,km: $\beta=-0.0037$, $t=-1.89$, $P_{\mathrm{wild}}=0.059$; $\leq 20$\,km: $t=-2.14$, $P_{\mathrm{wild}}=0.016$; $\leq 35$\,km: $t=-2.62$, $P_{\mathrm{wild}}=0.007$; boreholes $\leq 35$\,km: $t=-2.16$, $P_{\mathrm{wild}}=0.010$).}",
        "s4_caption",
    )

    # Table S5: physically isolated GWSA -> residual GWSA estimate (GWSA_res), independent -> non-overlapping, add IVW rows
    st = replace_exact(
        st,
        r"\caption{\textbf{Native $\sim 300$-km three-center GRACE/GRACE-FO (CSR RL06.3, JPL RL06.3 CRI, NASA GSFC RL06v2.0) TWSA and physically isolated GWSA closure.} Physical groundwater storage anomalies subtract strictly physical soil-moisture storage (SMSA), snow-water equivalent (SWEA), and surface channel storage (SWSA). Footprint invariance is verified across $\geq 65{,}000$, $\geq 100{,}000$, and $\geq 150{,}000\,\mathrm{km}^2$ macro-basins, 1,454 strictly non-overlapping $3^\circ\times 3^\circ$ mascon blocks, and both $5^\circ$ and $10^\circ$ spatial clustering.}",
        r"\caption{\textbf{Native $\sim 300$-km three-center GRACE/GRACE-FO (CSR RL06.3, JPL RL06.3 CRI, NASA GSFC RL06v2.0) TWSA and residual groundwater storage ($\mathrm{GWSA}_{\mathrm{res}}$) closure with error propagation.} Residual groundwater storage estimates subtract strictly physical soil-moisture (SMSA), snow-water equivalent (SWEA), and surface channel (SWSA) anomalies ($\mathrm{GWSA}_{\mathrm{res}} = \mathrm{TWSA}-\mathrm{SMSA}-\mathrm{SWEA}-\mathrm{SWSA}$). Macro-basin unit funnel: 196 geometric ($\geq 100{,}000\,\mathrm{km}^2$) $\rightarrow 194$ non-singleton FE (CPC 2002--2024) $\rightarrow 192$ non-singleton FE (ERA5 4-layer 2002--2022). Bottom rows report analytical error-propagated inverse-variance weighted (IVW, $\sigma_{\mathrm{TWSA}}^2+\sigma_{\mathrm{SMSA}}^2$; macro medians $\sigma_{\mathrm{TWSA}}=12.5$\,mm, $\sigma_{\mathrm{SMSA}}=19.4$\,mm) estimates across 194/192 macro-basins and 1,454 non-overlapping $3^\circ\times 3^\circ$ grid blocks.}",
        "s5_caption",
    )
    st = st.replace(r"G2 Independent $3^\circ\times 3^\circ$ Blocks", r"G2 Non-overlapping $3^\circ\times 3^\circ$ Blocks")
    st = st.replace("GWSA\\_CPC\\_Full2024\\_3Center", r"$\mathrm{GWSA}_{\mathrm{res}}$ (CPC, 3-Ctr)")
    st = st.replace("GWSA\\_ERA5\\_4Layer\\_3Center", r"$\mathrm{GWSA}_{\mathrm{res}}$ (ERA5 4L, 3-Ctr)")
    if "IVW Error-Prop" not in st:
        st = replace_exact(
            st,
            r"G2 $3^\circ\times 3^\circ$ Blocks ($10^\circ$ cl.) & $\mathrm{GWSA}_{\mathrm{res}}$ (CPC, 3-Ctr) & 12m & \texttt{gini\_mo\_local} & 1,454 & 8,809 & $-1.0852$ & $-7.50$ & $0.0005$ \\" + "\n" + r"\end{longtable}",
            r"G2 $3^\circ\times 3^\circ$ Blocks ($10^\circ$ cl.) & $\mathrm{GWSA}_{\mathrm{res}}$ (CPC, 3-Ctr) & 12m & \texttt{gini\_mo\_local} & 1,454 & 8,809 & $-1.0852$ & $-7.50$ & $0.0005$ \\" + "\n"
            r"\midrule" + "\n"
            r"G1 Macro-Basins (IVW Error-Prop.) & $\mathrm{GWSA}_{\mathrm{res}}$ (CPC, IVW) & 12m & \texttt{gini\_mo\_local} & 194 & 1,083 & $-0.5767$ & $-3.01$ & $0.0040$ \\" + "\n"
            r"G1 Macro-Basins (IVW Error-Prop.) & $\mathrm{GWSA}_{\mathrm{res}}$ (Multi-LSM, IVW) & 12m & \texttt{gini\_mo\_local} & 192 & 951 & $-0.2094$ & $-1.25$ & $0.2044$ \\" + "\n"
            r"G2 Non-overlap $3^\circ\times 3^\circ$ (IVW) & $\mathrm{GWSA}_{\mathrm{res}}$ (CPC, IVW) & 12m & \texttt{gini\_mo\_local} & 1,454 & 8,809 & $-0.7892$ & $-8.42$ & $0.0005$ \\" + "\n"
            r"G2 Non-overlap $3^\circ\times 3^\circ$ (IVW) & $\mathrm{GWSA}_{\mathrm{res}}$ (Multi-LSM, IVW) & 12m & \texttt{gini\_mo\_local} & 1,443 & 7,717 & $-0.4679$ & $-5.92$ & $0.0005$ \\" + "\n"
            r"\end{longtable}",
            "s5_ivw_rows",
        )

    # Table S6: unpumped -> low-irrigation reference + add strict ire == 0% row!
    st = replace_exact(
        st,
        r"across strictly unpumped/low-irrigation reference boreholes ($\mathrm{ire}\leq 5\%$, mean $\mathrm{ire}=1.34\%$)",
        r"across low-irrigation reference boreholes ($\mathrm{ire}\leq 5\%$, mean $\mathrm{ire}=1.34\%$; plus strict $\mathrm{ire}=0\%$ zero-irrigation audit, $n=504$ wells)",
        "s6_caption",
    )
    st = st.replace(r"Unpumped ref. ($\mathrm{ire}\leq 5\%$)", r"Low-irr. ref. ($\mathrm{ire}\leq 5\%$)")
    if r"Strict zero-irr. ($\mathrm{ire}=0\%$)" not in st:
        st = replace_exact(
            st,
            r"Low-irr. ref. ($\mathrm{ire}\leq 5\%$) & mirage\_nonpos\_gain & 1,723 & 36 & $+0.3044$ & $+7.61$ & $+2.66$ ($0.012$) \\",
            r"Low-irr. ref. ($\mathrm{ire}\leq 5\%$) & mirage\_nonpos\_gain & 1,723 & 36 & $+0.3044$ & $+7.61$ & $+2.66$ ($0.012$) \\" + "\n"
            r"Strict zero-irr. ($\mathrm{ire}=0\%$) & gw\_mirage\_either (504 wells) & 3,310 & 37 & $+0.2067$ & $+5.17$ & $+1.92$ ($P_{\mathrm{wild}}=0.092$) \\",
            "s6_ire0_row",
        )

    # Table S8 caption: note unclamped mrro - mrros equivalence
    st = replace_exact(
        st,
        r"despite strong surface runoff peak amplification ($t=+7.1$ to $+10.5$).}",
        r"despite strong surface runoff peak amplification ($t=+7.1$ to $+10.5$). Auditing strictly unclamped \texttt{mrro}$-$\texttt{mrros} against $\max(0,\texttt{mrro}-\texttt{mrros})$ confirms that \texttt{mrros}$>$\texttt{mrro} occurs on only $0.00\%$ (MPI-ESM1-2-LR, MPI-ESM-1-2-HAM) to $2.79\%$ (NorESM2-LM) of active spell-days, shifting delayed $[t+25,t+34]$ slopes by $\leq 4\times 10^{-5}$ and cumulative $[t,t+24]$ slopes by $\leq 4\times 10^{-4}$ (0/6 unclamped metrics exhibit a significant negative phase flip).}",
        "s8_caption",
    )

    # Table S9: Replace repeated MC median / 5th-95th block with distinct per-factor conditional swings (Delta Y_i), Si, STi, STi - Si!
    df_sw = pd.read_csv(P10_DIR / "phase10_sobol_conditional_swings.csv")
    fname_map = {
        "1_Specific_Yield_Sy": r"Specific yield ($S_{y,b}$)",
        "2_Ref_Soaking_Conc_C0": r"Ref. soaking conc. ($C_0$)",
        "3_Crossover_Threshold_Pstar": r"Crossover threshold ($P^*$)",
        "4_Empirical_Slope_Quiet_vs_Unfilt": r"Empirical slope (Quiet vs Unf.)",
        "5_Response_Bounding_Uncapped_vs_NonNeg": r"Response bounding (uncap/non-neg)",
        "6_CMIP6_ESM_Model_Structure": r"CMIP6 ESM model structure",
    }
    role_map = {
        "6_CMIP6_ESM_Model_Structure": "Dominant structural driver",
        "4_Empirical_Slope_Quiet_vs_Unfilt": "Secondary empirical driver",
        "1_Specific_Yield_Sy": "Tertiary aquifer factor",
        "2_Ref_Soaking_Conc_C0": "Minor sensitivity",
        "3_Crossover_Threshold_Pstar": "Negligible sensitivity",
        "5_Response_Bounding_Uncapped_vs_NonNeg": "Zero sensitivity",
    }

    sobol_lines: List[str] = [
        r"\midrule",
        r"\multicolumn{8}{@{}l}{\textbf{Saltelli--Jansen Sobol global variance decomposition (16,384 evaluations, SSP5-8.5 Metric 2 warming attenuation; zero repeated MC cells):}} \\",
        r"\textbf{Uncertain factor} & \textbf{Cond. 5--95\% (mm/yr)} & \textbf{$\Delta Y_i$ (mm/yr)} & \textbf{$\Delta Y_i$ (\% med.)} & \textbf{$S_i$} & \textbf{$S_{Ti}$} & \textbf{$S_{Ti}-S_i$} & \textbf{Physical role} \\",
        r"\midrule",
    ]
    for tier_key, tier_hdr in [
        ("Aquifer_HeteroSyb", r"\multicolumn{8}{@{}l}{\textit{Aquifer tier ($S_{y,b}$; overall 10,000-MC median $= 0.623\,\mathrm{mm\,yr}^{-1}$, 5th--95th interval $= [0.009,\,2.590]\,\mathrm{mm\,yr}^{-1}$):}} \\"),
        ("River_Baseflow_NoSy", r"\multicolumn{8}{@{}l}{\textit{River baseflow tier (no $S_y$; overall 10,000-MC median $= 0.441\,\mathrm{mm\,yr}^{-1}$, 5th--95th interval $= [0.000,\,1.893]\,\mathrm{mm\,yr}^{-1}$):}} \\"),
    ]:
        sobol_lines.append(tier_hdr)
        sub_t = df_sw[df_sw["constraint_tier"] == tier_key]
        for r in sub_t.itertuples(index=False):
            flab = fname_map[str(r.factor_name)]
            rlab = "Inactive (no $S_y$)" if (tier_key == "River_Baseflow_NoSy" and str(r.factor_name) == "1_Specific_Yield_Sy") else role_map[str(r.factor_name)]
            sobol_lines.append(
                f"{flab} & $[{r.cond_p05_mm_yr:.3f},\\,{r.cond_p95_mm_yr:.3f}]$ & ${r.cond_swing_mm_yr:.3f}$ & ${r.cond_swing_pct_of_med:.0f}\\%$ "
                f"& ${r.sobol_Si:.3f}$ & ${r.sobol_STi:.3f}$ & ${r.sobol_interaction_STi_minus_Si:.3f}$ & {rlab} \\\\"
            )

    new_sobol_block = "\n".join(sobol_lines) + "\n"
    m_sobol = re.search(
        r"\\midrule\n\\multicolumn\{8\}\{@\{\}l\}\{\\textbf\{Saltelli--Jansen Sobol.*?(?=\\midrule\n\\multicolumn\{8\}\{@\{\}l\}\{\\textbf\{Dynamic ISIMIP3b)",
        st,
        flags=re.S,
    )
    if not m_sobol:
        raise ValueError("Could not locate Sobol block inside supp_tables_s1_to_s9.tex!")
    st = st[: m_sobol.start()] + new_sobol_block + st[m_sobol.end() :]
    assert_safe_write(si_p).write_text(st, encoding="utf-8")

    # Verify 9/9 SI table captions at top and 0 repeated 0.623 / 0.441 cells!
    table_top_flags = []
    for m in re.finditer(r"\\begin\{(longtable|table)\}.*?\\end\{\1\}", st, flags=re.S):
        blk = m.group(0)
        cap = re.search(r"\\caption\{", blk)
        tr = re.search(r"\\toprule", blk)
        if cap and tr:
            table_top_flags.append(cap.start() < tr.start())
    assert len(table_top_flags) == 9 and all(table_top_flags), f"Top caption check failed: {table_top_flags}"
    assert st.count("0.623") == 1 and st.count("0.441") == 1, "Repeated MC median cells still present in Table S9!"
    print("    [OK] Updated Supplementary Tables 1-9 (9/9 top captions, 0 repeated Sobol MC cells) & Extended Data Table 1.")


def update_manuscript_si_cover_tex() -> None:
    print(">>> [Script 50 Step 3] Calibrating terminology, modesty & explicit P_wild across Main Text, Methods, SI & Cover Letter ...")

    # --- 1. Main_Manuscript_NCC.tex ---
    mp = MS_DIR / "Main_Manuscript_NCC.tex"
    mt = mp.read_text(encoding="utf-8")

    # Abstract
    mt = replace_exact(
        mt,
        r"flood peaks ($t=+7.28$) while attenuating delayed baseflow ($P_{\mathrm{wild}}=0.0205$), upland aquifer recovery ($P_{\mathrm{wild}}=0.0060$, whereas flat shallow floodplains gain overbank recharge), and macro-scale groundwater storage ($P_{\mathrm{wild}}=0.0020$). Concentrated deluges extend hydrological recovery lags by 4.8--11.8 days and leave 71.2\% of unpumped operational US Drought Monitor relief months subsurface-depleted.",
        r"flood peaks ($t=+7.28$, $P_{\mathrm{wild}}=0.0005$) while attenuating delayed baseflow ($P_{\mathrm{wild}}=0.0205$), upland aquifer recovery ($P_{\mathrm{wild}}=0.0060$, whereas flat shallow floodplains gain overbank recharge), and macro-scale residual groundwater storage ($P_{\mathrm{wild}}=0.0020$). Concentrated deluges extend hydrological recovery lags by 4.8--11.8 days and leave 71.2\% of low-irrigation reference US Drought Monitor relief months subsurface-depleted.",
        "abstract_calib",
    )

    # Intro paragraph 3
    mt = replace_exact(
        mt,
        r"across 196 macro-basins ($\geq 100{,}000\,\mathrm{km}^2$) and 1,454 independent $3^\circ\times 3^\circ$ blocks.",
        r"across 196 macro-basins ($\geq 100{,}000\,\mathrm{km}^2$; 194 non-singleton fixed-effects units in CPC and 192 in ERA5) and 1,454 non-overlapping $3^\circ\times 3^\circ$ grid blocks.",
        "intro_blocks",
    )

    # Section 1: explicit P_wild on flood peaks, baseflow, natural, Australia, + strict >=68-day zero-overlap audit
    mt = replace_exact(
        mt,
        r"extreme-minus-moderate Wald contrast $\Delta\beta = +0.0311$, $t = +4.11$).",
        r"extreme-minus-moderate Wald contrast $\Delta\beta = +0.0311$, $t = +4.11$, $P_{\mathrm{wild}} = 0.0005$).",
        "s1_peak_pwild",
    )
    mt = replace_exact(
        mt,
        r"Consistent reversals emerge in recursive Lyne--Hollick\cite{LyneHollick1979} baseflow (Unfiltered $\beta = -0.0394$, $P_{\mathrm{wild}} = 0.0205$, $q = 0.0487$; Wald $t = -3.67$), Eckhardt\cite{Eckhardt2005Baseflow} baseflow (Wald $t = -3.41$), natural basins ($\mathrm{DOR}\leq 5\%$, Unfiltered $\beta = -0.0397$, $t = -2.12$), and standalone Australian catchments ($n = 561$, Unfiltered $\beta = -0.0277$, $t = -2.06$). Attenuated river low flow persists through days $[t+35,t+45]$ under both Quiet ($P_{\mathrm{wild}} = 0.0005$) and Unfiltered IRF ($\beta = -0.0446$, $P_{\mathrm{wild}} = 0.0440$) before subsequent weather overwrites single-storm memory by days $[t+46,t+60]$ (Extended Data Fig.~\ref{edfig:1}c).",
        r"Consistent reversals emerge in recursive Lyne--Hollick\cite{LyneHollick1979} baseflow (Unfiltered $\beta = -0.0394$, $P_{\mathrm{wild}} = 0.0205$, $q = 0.0487$; Wald $t = -3.67$, $P_{\mathrm{wild}} = 0.0025$), Eckhardt\cite{Eckhardt2005Baseflow} baseflow (Wald $t = -3.41$, $P_{\mathrm{wild}} = 0.0015$), natural basins ($\mathrm{DOR}\leq 5\%$, Unfiltered $\beta = -0.0397$, $t = -2.12$, $P_{\mathrm{wild}} = 0.0595$), and standalone Australian catchments ($n = 561$, Unfiltered $\beta = -0.0277$, $t = -2.06$, $P_{\mathrm{wild}} = 0.0725$). Attenuated river low flow persists through days $[t+35,t+45]$ under both Quiet ($P_{\mathrm{wild}} = 0.0005$) and Unfiltered IRF ($\beta = -0.0446$, $t = -2.25$, $P_{\mathrm{wild}} = 0.0440$) before subsequent weather overwrites single-storm memory by days $[t+46,t+60]$ (Extended Data Fig.~\ref{edfig:1}c); enforcing strict $\geq 68$-day zero-overlap separation across $[t-7,t+60]$ confirms persistent Quiet river attenuation across $[t+25,t+34]$ ($t = -2.56$, $P_{\mathrm{wild}} = 0.0140$), $[t+35,t+45]$ ($t = -4.25$, $P_{\mathrm{wild}} = 0.0010$), and $[t+46,t+60]$ ($t = -5.53$, $P_{\mathrm{wild}} = 0.0010$) and Unfiltered borehole attenuation through $[t+25,t+34]$ ($t = -2.19$, $P_{\mathrm{wild}} = 0.0200$) and $[t+35,t+45]$ ($t = -2.09$, $P_{\mathrm{wild}} = 0.0300$).",
        "s1_rivers_pwild_68d",
    )

    # Borehole paragraph: explicit P_wild & low-irrigation reference
    mt = replace_exact(
        mt,
        r"all-spell $\geq P_{92}$ $t = -5.05$, Wald $P_{\mathrm{wild}} = 0.0285$).",
        r"all-spell $\geq P_{92}$ $t = -5.05$, $P_{\mathrm{wild}} = 0.0005$; Wald $P_{\mathrm{wild}} = 0.0285$).",
        "s1_bh_allspell_pwild",
    )
    mt = replace_exact(
        mt,
        r"unpumped upland wells $\mathrm{ire}\leq 5\%$, $n = 993$: $t = -4.59$, $P_{\mathrm{wild}} = 0.0005$",
        r"low-irrigation reference upland wells $\mathrm{ire}\leq 5\%$, $n = 993$: $t = -4.59$, $P_{\mathrm{wild}} = 0.0005$",
        "s1_bh_lowirr",
    )

    # Sub-daily paragraph: explicit P_wild + WMO 1-h distance decay
    mt = replace_exact(
        mt,
        r"whereas 6--24\,h concentration governs extreme $\geq P_{92}$ synoptic deluges ($C_{\mathrm{6h}}$ $t = -3.16$; $C_{\mathrm{24h,roll}}$ $t = -5.78$) as catchment-scale hillslope saturation and stormflow routing integrate over multi-hour fronts.",
        r"whereas 6--24\,h concentration governs extreme $\geq P_{92}$ synoptic deluges ($C_{\mathrm{6h}}$ $t = -3.16$, $P_{\mathrm{wild}} = 0.0025$; $C_{\mathrm{24h,roll}}$ $t = -5.78$, $P_{\mathrm{wild}} = 0.0005$) as catchment-scale hillslope saturation and stormflow routing integrate over multi-hour fronts. Stratifying paired WMO 1-h gauges by separation distance ($\leq 10$, $\leq 20$, $\leq 35$\,km) confirms modest convective decorrelation ($\rho = 0.216 \to 0.201$ in rivers; $0.358 \to 0.323$ in boreholes) alongside consistently negative 3-h burst slopes across all radii (rivers: $t = -1.89$, $P_{\mathrm{wild}} = 0.0589$ at $\leq 10$\,km; $t = -2.14$, $P_{\mathrm{wild}} = 0.0160$ at $\leq 20$\,km; $t = -2.62$, $P_{\mathrm{wild}} = 0.0070$ at $\leq 35$\,km; boreholes $\leq 35$\,km: $t = -2.16$, $P_{\mathrm{wild}} = 0.0100$).",
        "s1_subdaily_wmo",
    )

    # GRACE section: Residual GWSA estimate (GWSA_res), 196->194->192 funnel, error propagation IVW, non-overlapping 3x3 grid blocks, ResOpsUS explicit P_wild
    mt = replace_exact(
        mt,
        r"\section*{Native-footprint three-center gravimetric TWSA and GWSA closure}",
        r"\section*{Native-footprint three-center gravimetric TWSA and residual $\mathrm{GWSA}_{\mathrm{res}}$ closure}",
        "s2_heading",
    )
    mt = replace_exact(
        mt,
        r"we aggregate active global catchments into 196 contiguous Pfafstetter macro-basins $\geq 100{,}000\,\mathrm{km}^2$ (masking 122 smaller coastal basins) and independently replicate all regressions across 1,454 strictly non-overlapping $3^\circ\times 3^\circ$ mascon blocks over April 2002 to December 2024 (Fig.~\ref{fig:2}, Extended Data Fig.~\ref{edfig:5}, Supplementary Table~5). Across CSR RL06.3, JPL RL06.3 CRI, and NASA GSFC RL06v2.0, we evaluate total terrestrial water storage retention ($\Delta\mathrm{TWSA}/P_{\mathrm{mo}}$) alongside physically isolated groundwater storage retention ($\Delta\mathrm{GWSA}/P_{\mathrm{mo}}$), subtracting strictly physical soil-moisture ($\mathrm{SMSA}$), snow-water-equivalent ($\mathrm{SWEA}$), and surface-channel ($\mathrm{SWSA}$) storage anomalies.",
        r"we aggregate active global catchments into 196 contiguous Pfafstetter macro-basins $\geq 100{,}000\,\mathrm{km}^2$ (masking 122 smaller coastal basins; yielding 194 non-singleton fixed-effects units in 2002--2024 CPC panels and 192 in 2002--2022 ERA5 panels) and replicate all regressions across 1,454 non-overlapping $3^\circ\times 3^\circ$ grid blocks over April 2002 to December 2024 (Fig.~\ref{fig:2}, Extended Data Fig.~\ref{edfig:5}, Supplementary Table~5). Across CSR RL06.3, JPL RL06.3 CRI, and NASA GSFC RL06v2.0, we evaluate total terrestrial water storage retention ($\Delta\mathrm{TWSA}/P_{\mathrm{mo}}$) alongside a residual groundwater storage estimate ($\mathrm{GWSA}_{\mathrm{res}} = \mathrm{TWSA} - \mathrm{SMSA} - \mathrm{SWEA} - \mathrm{SWSA}$), explicitly propagating cross-center $\mathrm{TWSA}$ and cross-model soil-moisture ($\mathrm{SMSA}$) uncertainty.",
        "s2_grace_intro",
    )
    mt = replace_exact(
        mt,
        r"Isolating physical subsurface storage preserves and sharpens the penalty: macro-basin $\mathrm{GWSA}$ retention declines significantly under both ERA5 4-layer soil-water subtraction ($\beta = -0.504$, $P_{\mathrm{wild}} = 0.0280$) and full-period NOAA CPC soil-water subtraction ($\beta = -0.974$, $P_{\mathrm{wild}} = 0.0005$ at 1-month lag; $\beta = -0.832$, $P_{\mathrm{wild}} = 0.0020$ at 1--2-month lag). Across the 1,454 independent $3^\circ\times 3^\circ$ blocks, all three centers again agree on negative post-drought $\mathrm{TWSA}$ retention (all $P_{\mathrm{wild}}<0.05$) and pronounced $\mathrm{GWSA}$ attenuation ($\beta = -1.085$, $t = -9.41$, $P_{\mathrm{wild}} = 0.0005$), remaining invariant to $\geq 65{,}000$ and $\geq 150{,}000\,\mathrm{km}^2$ cutoffs and $10^\circ\times 10^\circ$ spatial clustering (Extended Data Fig.~\ref{edfig:5}c).",
        r"Subtracting non-groundwater reservoirs preserves the penalty in residual $\mathrm{GWSA}_{\mathrm{res}}$: macro-basin retention declines under both ERA5 4-layer soil-water subtraction ($n=192$, $\beta = -0.504$, $P_{\mathrm{wild}} = 0.0280$) and full-period NOAA CPC subtraction ($n=194$, $\beta = -0.974$, $P_{\mathrm{wild}} = 0.0005$ at 1-month lag; $\beta = -0.832$, $P_{\mathrm{wild}} = 0.0020$ at 1--2-month lag). Formal error-propagated inverse-variance weighted (IVW) regressions accounting for cross-center $\sigma_{\mathrm{TWSA}} = 12.5\,\mathrm{mm}$ and cross-LSM $\sigma_{\mathrm{SMSA}} = 19.4\,\mathrm{mm}$ confirm significant attenuation in macro-basin CPC $\mathrm{GWSA}_{\mathrm{res}}$ ($\beta = -0.577$, $t = -3.01$, $P_{\mathrm{wild}} = 0.0040$; multi-LSM mean $\beta = -0.209$, $P_{\mathrm{wild}} = 0.2044$) and across the 1,454 non-overlapping $3^\circ\times 3^\circ$ grid blocks for all three $\mathrm{TWSA}$ centers (all $P_{\mathrm{wild}}<0.05$), CPC $\mathrm{GWSA}_{\mathrm{res}}$ ($\beta = -1.085$, $t = -9.41$, $P_{\mathrm{wild}} = 0.0005$), and multi-LSM IVW $\mathrm{GWSA}_{\mathrm{res}}$ ($\beta = -0.468$, $t = -5.92$, $P_{\mathrm{wild}} = 0.0005$), remaining invariant to $\geq 65{,}000$ and $\geq 150{,}000\,\mathrm{km}^2$ cutoffs and $10^\circ\times 10^\circ$ spatial clustering (Extended Data Fig.~\ref{edfig:5}c).",
        "s2_grace_results",
    )
    mt = replace_exact(
        mt,
        r"without sustained $\mathrm{GWSA}$ recovery (Fig.~\ref{fig:2}e).",
        r"without sustained $\mathrm{GWSA}_{\mathrm{res}}$ recovery (Fig.~\ref{fig:2}e).",
        "s2_fig2e_ref",
    )
    mt = replace_exact(
        mt,
        r"(Wald outflow $\Delta\beta = +0.480$, $t = +2.10$; capture $\Delta\beta = -0.513$, $t = -1.96$)",
        r"(Wald outflow $\Delta\beta = +0.480$, $t = +2.10$, $P_{\mathrm{wild}} = 0.0790$ across 23 $5^\circ$ clusters and $0.0705$ across 87 individual dams; capture $\Delta\beta = -0.513$, $t = -1.96$, $P_{\mathrm{wild}} = 0.1124$ across 23 clusters and $0.0935$ across 87 dams)",
        "s2_resops_pwild",
    )

    # USDM section: low-irrigation reference + strict ire == 0% check
    mt = replace_exact(
        mt,
        r"Restricting strictly to 1,385 zero-to-low-irrigation reference boreholes ($\mathrm{ire}\leq 5\%$, mean $\mathrm{ire} = 1.34\%$) reproduces this exact shift (63.9\% to 71.2\% persistent drought; 76.0\% combined). In a two-way Well $+$ Calendar-Month fixed-effects model controlling for $P_{\mathrm{mo}}$ and $\ln P_{\mathrm{mo}}$, higher intra-monthly concentration significantly increases unrecovered aquifer probability in unpumped reference wells ($\beta = +0.118$, $t = +2.09$, $P_{\mathrm{wild}} = 0.0428$; daily $\geq P_{90}$ unpumped wells $\beta = +0.264$, $P_{\mathrm{wild}} = 0.0012$).",
        r"Restricting strictly to 1,385 low-irrigation reference boreholes ($\mathrm{ire}\leq 5\%$, mean $\mathrm{ire} = 1.34\%$) reproduces this exact shift (63.9\% to 71.2\% persistent drought; 76.0\% combined). In a two-way Well $+$ Calendar-Month fixed-effects model controlling for $P_{\mathrm{mo}}$ and $\ln P_{\mathrm{mo}}$, higher intra-monthly concentration significantly increases unrecovered aquifer probability in low-irrigation reference wells ($\beta = +0.118$, $t = +2.09$, $P_{\mathrm{wild}} = 0.0428$; daily $\geq P_{90}$ low-irrigation wells $\beta = +0.264$, $P_{\mathrm{wild}} = 0.0012$), with consistent direction and steeper point magnitude in the strict zero-irrigation subset ($\mathrm{ire}=0\%$, $n = 504$ wells, $3{,}448$ well-months: 74.8\% unrecovered, $\Delta = +5.17\,\mathrm{pp}$ per $+0.25\,C_{\mathrm{mo}}$, $t = +1.92$, $P_{\mathrm{wild}} = 0.0920$).",
        "s3_usdm_lowirr",
    )

    # Trends section: ERA5 Tropics explicit P_wild
    mt = replace_exact(
        mt,
        r"Sharpening is strongest in the $30^\circ\mathrm{S}\text{--}30^\circ\mathrm{N}$ tropics/subtropics (ERA5 $t = +6.90$) and northern mid-latitudes (Fig.~\ref{fig:4}a,b).",
        r"Temperature-associated sharpening is strongest in the $30^\circ\mathrm{S}\text{--}30^\circ\mathrm{N}$ tropics/subtropics (ERA5 $t = +6.90$, $P_{\mathrm{wild}} = 0.0005$) and northern mid-latitudes (Fig.~\ref{fig:4}a,b).",
        "s4_era5_tropics_pwild",
    )

    # CMIP6 section: explicit P_wild on benchmarks, GWSA_res, unclamped mrro - mrros equivalence
    mt = replace_exact(
        mt,
        r"compared with $t = -2.09$ to $-3.67$ ($P_{\mathrm{wild}}\leq 0.041$) in observed rivers, $t = -4.37$ in boreholes, and $t = -3.76$ in 300-km $\mathrm{GWSA}$ (Fig.~\ref{fig:5}b).",
        r"compared with $t = -2.09$ to $-3.67$ ($P_{\mathrm{wild}} = 0.0025\text{--}0.0435$) in observed rivers, $t = -4.37$ ($P_{\mathrm{wild}} = 0.0005$) in boreholes, and $t = -3.75$ ($P_{\mathrm{wild}} = 0.0005$) in 300-km residual $\mathrm{GWSA}_{\mathrm{res}}$ (Fig.~\ref{fig:5}b).",
        "s5_obs_bench_pwild",
    )
    mt = replace_exact(
        mt,
        r"0 of 3 reproduce a significant negative Stage-III Wald reversal in native daily subsurface drainage (\texttt{mrro}$-$\texttt{mrros}: $t = -1.60$ to $+0.34$, all $P_{\mathrm{wild}}\geq 0.106$).",
        r"0 of 3 reproduce a significant negative Stage-III Wald reversal in native daily subsurface drainage (\texttt{mrro}$-$\texttt{mrros}: $t = -1.60$ to $+0.34$, all $P_{\mathrm{wild}}\geq 0.106$). Auditing strictly unclamped \texttt{mrro}$-$\texttt{mrros} against $\max(0,\texttt{mrro}-\texttt{mrros})$ confirms that \texttt{mrros}$>$\texttt{mrro} occurs on only $0.00\%$ (MPI-ESM1-2-LR and MPI-ESM-1-2-HAM) to $2.79\%$ (NorESM2-LM) of active spell-days, shifting delayed $[t+25,t+34]$ slopes by $\leq 4\times 10^{-5}$ and cumulative $[t,t+24]$ slopes by $\leq 4\times 10^{-4}$ (0/6 unclamped metrics exhibit a significant negative flip).",
        "s5_unclamped_mrros",
    )
    mt = replace_exact(
        mt,
        r"and specific-yield-free 300-km GRACE $\mathrm{GWSA}$ (Extended Data Fig.~\ref{edfig:8}, Supplementary Table~9).",
        r"and specific-yield-free 300-km GRACE $\mathrm{GWSA}_{\mathrm{res}}$ (Extended Data Fig.~\ref{edfig:8}, Supplementary Table~9).",
        "s5_grace_res_proj",
    )

    # Methods section calibrations
    mt = replace_exact(
        mt,
        r"enforcing a strict minimum 42-day inter-event separation",
        r"enforcing a strict minimum 42-day inter-event separation (independently audited at $\geq 68$ days for strictly zero window overlap across $[t-7,t+60]$)",
        "meth_68d",
    )
    mt = replace_exact(
        mt,
        r"strictly unpumped upland aquifers ($\geq 5\,\mathrm{m}$ and $\mathrm{ire}\leq 5\%$, $n = 993$)",
        r"low-irrigation reference upland aquifers ($\geq 5\,\mathrm{m}$ and $\mathrm{ire}\leq 5\%$, $n = 993$)",
        "meth_bh_lowirr",
    )
    mt = replace_exact(
        mt,
        r"For sub-daily infiltration-excess validation, we paired 272 hydrometric and borehole stations located within $\leq 35\,\mathrm{km}$ of continuous in-situ 1-hour WMO/ASOS/DWD/BoM meteorological gauges (2001--2024; 3,136 post-drought deluges)",
        r"For sub-daily infiltration-excess validation, we paired 272 hydrometric and borehole stations located within $\leq 35\,\mathrm{km}$ of continuous in-situ 1-hour WMO/ASOS/DWD/BoM meteorological gauges (2001--2024; 3,136 post-drought deluges; additionally stratified at $\leq 10$, $\leq 15$, $\leq 20$, $\leq 25$, and $\leq 35\,\mathrm{km}$ to quantify convective spatial-separation attenuation)",
        "meth_wmo_dist",
    )
    mt = replace_exact(
        mt,
        r"To deconfound agricultural groundwater abstraction, records were stratified into zero-to-low-irrigation reference boreholes ($\mathrm{ire}\leq 5\%$, $n = 1{,}385$, mean $\mathrm{ire} = 1.34\%$) versus irrigated aquifers ($\mathrm{ire}>5\%$, mean $\mathrm{ire} = 17.3\%$).",
        r"To deconfound agricultural groundwater abstraction, records were stratified into low-irrigation reference boreholes ($\mathrm{ire}\leq 5\%$, $n = 1{,}385$, mean $\mathrm{ire} = 1.34\%$; independently verified in the strict zero-irrigation subset $\mathrm{ire}=0\%$, $n = 504$ wells) versus irrigated aquifers ($\mathrm{ire}>5\%$, mean $\mathrm{ire} = 17.3\%$).",
        "meth_usdm_ire0",
    )
    mt = replace_exact(
        mt,
        r"\subsection*{Native-footprint three-center GRACE TWSA and physical GWSA isolation}",
        r"\subsection*{Native-footprint three-center GRACE TWSA and residual $\mathrm{GWSA}_{\mathrm{res}}$ estimation}",
        "meth_grace_heading",
    )
    mt = replace_exact(
        mt,
        r"(Panel G1) 196 contiguous Pfafstetter macro-basins $\geq 100{,}000\,\mathrm{km}^2$ formed by merging nested Level-05 units (leaving 122 smaller coastal basins $<100{,}000\,\mathrm{km}^2$ explicitly masked in neutral alabaster, with footprint sensitivity audits at $\geq 65{,}000\,\mathrm{km}^2$ and $\geq 150{,}000\,\mathrm{km}^2$), and (Panel G2) 1,454 strictly non-overlapping $3^\circ\times 3^\circ$ land mascon blocks (median area $80{,}892\,\mathrm{km}^2$, guaranteeing mathematically zero spatial oversampling).",
        r"(Panel G1) 196 contiguous Pfafstetter macro-basins $\geq 100{,}000\,\mathrm{km}^2$ formed by merging nested Level-05 units (leaving 122 smaller coastal basins $<100{,}000\,\mathrm{km}^2$ masked in neutral alabaster; sample funnel: 196 geometric $\rightarrow 194$ non-singleton FE units in 2002--2024 CPC panels $\rightarrow 192$ non-singleton FE units in 2002--2022 ERA5 4-layer panels, with footprint audits at $\geq 65{,}000$ and $\geq 150{,}000\,\mathrm{km}^2$), and (Panel G2) 1,454 non-overlapping $3^\circ\times 3^\circ$ grid blocks (median area $80{,}892\,\mathrm{km}^2$, guaranteeing mathematically zero spatial oversampling).",
        "meth_grace_funnel",
    )
    mt = replace_exact(
        mt,
        r"To isolate subsurface groundwater storage without biological or vegetation-flux assumptions, we subtracted strictly physical non-groundwater storage anomalies relative to the 2004--2009 GRACE baseline:" + "\n" + r"\begin{equation}" + "\n" + r"\mathrm{GWSA}_{u,m} = \mathrm{TWSA}_{u,m} - \mathrm{SMSA}_{u,m} - \mathrm{SWEA}_{u,m} - \mathrm{SWSA}_{u,m},",
        r"To construct a residual groundwater storage estimate ($\mathrm{GWSA}_{\mathrm{res}}$) without biological or surface-flux-partitioning assumptions, we subtracted strictly physical non-groundwater storage anomalies relative to the 2004--2009 GRACE baseline:" + "\n" + r"\begin{equation}" + "\n" + r"\mathrm{GWSA}_{\mathrm{res},u,m} = \mathrm{TWSA}_{u,m} - \mathrm{SMSA}_{u,m} - \mathrm{SWEA}_{u,m} - \mathrm{SWSA}_{u,m},",
        "meth_gwsa_eq",
    )
    mt = replace_exact(
        mt,
        r"with 2,000-replication wild cluster bootstrap across both $5^\circ$ and $10^\circ$ spatial clusters.",
        r"with 2,000-replication wild cluster bootstrap across both $5^\circ$ and $10^\circ$ spatial clusters. Formal analytical error propagation additionally estimated inverse-variance weighted (IVW) fixed-effects regressions weighting each observation by $(\sigma_{\mathrm{TWSA}}^2 + \sigma_{\mathrm{SMSA}}^2)/P_{u,m}^2$ derived from inter-center CSR/JPL/GSFC spread ($\sigma_{\mathrm{TWSA}}$) and cross-LSM ERA5--CPC soil-moisture spread ($\sigma_{\mathrm{SMSA}}$).",
        "meth_grace_ivw",
    )
    mt = replace_exact(
        mt,
        r"To separate anthropogenic trends from internal ocean--atmosphere modes,",
        r"To separate climate-mode-adjusted trends and temperature-associated sharpening from internal ocean--atmosphere modes (noting that only three \texttt{hist-nat} daily precipitation models exist in the Pangeo CMIP6 archive),",
        "meth_anthro_replace",
    )
    mt = replace_exact(
        mt,
        r"computing native daily subsurface drainage $q_{\mathrm{sub}} = \max(0, \mathrm{mrro}-\mathrm{mrros})$ and surface peak runoff $q_{s,\max}$ identically under Quiet and Unfiltered IRF protocols.",
        r"evaluating strictly unclamped native daily subsurface drainage $q_{\mathrm{sub}} = \mathrm{mrro}-\mathrm{mrros}$ directly against clamped $\max(0,\mathrm{mrro}-\mathrm{mrros})$ across both delayed $[t+25,t+34]$ and cumulative $[t,t+24]$ windows alongside surface peak runoff $q_{s,\max}$ under Quiet and Unfiltered IRF protocols.",
        "meth_unclamped_mrros",
    )
    mt = replace_exact(
        mt,
        r"and (iii) specific-yield-free 300-km three-center GRACE $\mathrm{GWSA}$.",
        r"and (iii) specific-yield-free 300-km three-center GRACE $\mathrm{GWSA}_{\mathrm{res}}$.",
        "meth_proj_gwsa",
    )
    mt = replace_exact(
        mt,
        r"All derived statistical ledgers, locked v4 JSON manifests, empirical plot caches, and Source Data files (\texttt{Source\_Data.xlsx}) are archived on Zenodo (\url{https://doi.org/10.5281/zenodo.25178992}).",
        r"All derived statistical ledgers, locked v4/v5 JSON manifests (\texttt{master\_manuscript\_numbers\_v5\_lock.json}), empirical plot caches, and Source Data files (\texttt{Source\_Data.xlsx}) are archived on Zenodo (\url{https://doi.org/10.5281/zenodo.25178992}).",
        "data_avail_v5",
    )
    mt = replace_exact(
        mt,
        r"All analysis, fixed-effects regression, wild cluster bootstrap, Sobol sensitivity, figure generation, and forensic audit scripts (\texttt{src/01}--\texttt{src/48}) are openly available on GitHub",
        r"All active analysis, fixed-effects regression, wild cluster bootstrap, Sobol sensitivity, figure generation, and 8-pass forensic audit scripts (clean public repository \texttt{v2.1.0}, through \texttt{src/51}, excluding superseded v1 exploratory prototypes) are openly available on GitHub",
        "code_avail_v51",
    )

    # Captions in Main_Manuscript_NCC.tex
    mt = replace_exact(
        mt,
        r"\caption{\textbf{Geometrically dissolved native $\sim 300$-km three-center GRACE/GRACE-FO terrestrial and isolated groundwater storage closure (2002--2024).} \textbf{a,b}, Paired six-continent maps of post-drought deluge retention sensitivity ($\Delta S/P_{\mathrm{mo}}$ vs sub-monthly rainfall concentration) strictly across 196 geometrically dissolved macro-basins $\geq 100{,}000\,\mathrm{km}^2$ for total terrestrial water storage anomalies ($\mathrm{TWSA}$, \textbf{a}) and physically isolated groundwater storage anomalies ($\mathrm{GWSA} = \mathrm{TWSA} - \mathrm{SMSA} - \mathrm{SWEA} - \mathrm{SWSA}$, \textbf{b}); 122 smaller coastal watersheds ($<100{,}000\,\mathrm{km}^2$) are masked in neutral alabaster. \textbf{c}, Half-violin raincloud and interquartile distributions across 1,454 independent $3^\circ\times 3^\circ$ mascon blocks for CSR RL06.3, JPL RL06.3 CRI, NASA GSFC RL06v2.0, and three-center isolated $\mathrm{GWSA}$ (all $P_{\mathrm{wild}}<0.05$). \textbf{d}, Connected dumbbell comparison of $\mathrm{TWSA}$ versus $\mathrm{GWSA}$ post-drought retention slopes across eight major world river basins. \textbf{e}, Within-basin-by-month demeaned post-drought impulse-response composite (months $-2$ to $+4$) contrasting soaking versus concentrated whiplash $\mathrm{TWSA}$ and isolated $\mathrm{GWSA}$ storage trajectories ($\pm 1$ SE bands).}",
        r"\caption{\textbf{Geometrically dissolved native $\sim 300$-km three-center GRACE/GRACE-FO terrestrial and residual groundwater storage ($\mathrm{GWSA}_{\mathrm{res}}$) closure (2002--2024).} \textbf{a,b}, Paired six-continent maps of post-drought deluge retention sensitivity ($\Delta S/P_{\mathrm{mo}}$ vs sub-monthly rainfall concentration) strictly across 196 geometrically dissolved macro-basins $\geq 100{,}000\,\mathrm{km}^2$ (194 non-singleton FE units in CPC; 192 in ERA5) for total terrestrial water storage anomalies ($\mathrm{TWSA}$, \textbf{a}) and residual groundwater storage estimates ($\mathrm{GWSA}_{\mathrm{res}} = \mathrm{TWSA} - \mathrm{SMSA} - \mathrm{SWEA} - \mathrm{SWSA}$, \textbf{b}); 122 smaller coastal watersheds ($<100{,}000\,\mathrm{km}^2$) are masked in neutral alabaster. \textbf{c}, Half-violin raincloud and interquartile distributions across 1,454 non-overlapping $3^\circ\times 3^\circ$ grid blocks for CSR RL06.3, JPL RL06.3 CRI, NASA GSFC RL06v2.0, and three-center residual $\mathrm{GWSA}_{\mathrm{res}}$ (all $P_{\mathrm{wild}}<0.05$). \textbf{d}, Connected dumbbell comparison of $\mathrm{TWSA}$ versus $\mathrm{GWSA}_{\mathrm{res}}$ post-drought retention slopes across eight major world river basins. \textbf{e}, Within-basin-by-month demeaned post-drought impulse-response composite (months $-2$ to $+4$) contrasting soaking versus concentrated whiplash $\mathrm{TWSA}$ and residual $\mathrm{GWSA}_{\mathrm{res}}$ storage trajectories ($\pm 1$ SE bands).}",
        "fig2_caption",
    )
    mt = replace_exact(
        mt,
        r"unrecovered groundwater drought persistence across 1,385 unpumped CONUS reference boreholes ($\mathrm{ire}\leq 5\%$)",
        r"unrecovered groundwater drought persistence across 1,385 low-irrigation reference CONUS boreholes ($\mathrm{ire}\leq 5\%$)",
        "fig3a_caption",
    )
    mt = replace_exact(
        mt,
        r"confirming significant unrecovered persistence in unpumped reference boreholes ($P_{\mathrm{wild}}=0.0428$; daily $\geq P_{90}$ $P_{\mathrm{wild}}=0.0012$).}",
        r"confirming significant unrecovered persistence in low-irrigation reference boreholes ($\mathrm{ire}\leq 5\%$, $P_{\mathrm{wild}}=0.0428$; daily $\geq P_{90}$ $P_{\mathrm{wild}}=0.0012$; consistent in strict $\mathrm{ire}=0\%$, $n=504$ wells, $\Delta=+5.17$\,pp, $P_{\mathrm{wild}}=0.0920$).}",
        "fig3d_caption",
    )
    mt = replace_exact(
        mt,
        r"and GRACE $\mathrm{GWSA}$ (bold frames mark significant $t<-1.96$).",
        r"and GRACE $\mathrm{GWSA}_{\mathrm{res}}$ (bold frames mark significant $t<-1.96$).",
        "fig5b_caption",
    )
    mt = replace_exact(
        mt,
        r"\caption{\textbf{Independent $3^\circ\times 3^\circ$ GRACE mascon block maps and spatial-footprint invariance.} \textbf{a,b}, Global maps of post-drought deluge $\mathrm{TWSA}$ (\textbf{a}) and physically isolated $\mathrm{GWSA}$ (\textbf{b}) retention slopes across 1,454 strictly non-overlapping $3^\circ\times 3^\circ$ land blocks (zero spatial oversampling).",
        r"\caption{\textbf{Non-overlapping $3^\circ\times 3^\circ$ GRACE grid-block maps and spatial-footprint invariance.} \textbf{a,b}, Global maps of post-drought deluge $\mathrm{TWSA}$ (\textbf{a}) and residual groundwater storage estimate $\mathrm{GWSA}_{\mathrm{res}}$ (\textbf{b}) retention slopes across 1,454 non-overlapping $3^\circ\times 3^\circ$ grid blocks (zero spatial oversampling; macro-basin funnel $196\rightarrow 194\rightarrow 192$).",
        "edfig5_caption",
    )
    mt = replace_exact(
        mt,
        r"and specific-yield-free 300-km three-center GRACE $\mathrm{GWSA}$.}",
        r"and specific-yield-free 300-km three-center GRACE $\mathrm{GWSA}_{\mathrm{res}}$.}",
        "edfig8_caption",
    )
    mt = replace_exact(
        mt,
        r"This physical timescale crossover reconciles why local convective cloudbursts impair recharge even during mid-sized post-drought events, while synoptic atmospheric-river and cyclonic deluges govern basin-scale subsurface deficits once hillslope storage thresholds are surpassed\cite{Wasko2021Antecedent,Tarasova2023RunoffGeneration,Fowler2021SubDaily}. Moreover, the strong monotonic rank concordance confirms that calendar daily concentration $C_{15,\mathrm{1d}}$ serves as a physically faithful macro-scale proxy for sub-daily storm compression across historical gauge networks and global climate model archives where hourly rainfall records remain sparse.",
        r"This timescale crossover reconciles why convective cloudbursts impair moderate-storm recharge whereas synoptic deluges govern basin-scale deficits above hillslope storage thresholds\cite{Wasko2021Antecedent,Tarasova2023RunoffGeneration,Fowler2021SubDaily}, confirming daily $C_{15,\mathrm{1d}}$ as a faithful macro-scale proxy for sub-daily storm compression.",
        "s1_subdaily_tighten",
    )
    mt = replace_exact(
        mt,
        r"Consequently, engineered surface storage cannot fully buffer hydroclimate whiplash under static flood-control rule curves: when multi-week inflows arrive in one-to-two-day surges, operators must prioritize dam safety and downstream flood space by spilling water that would otherwise replenish carryover storage for subsequent dry seasons\cite{Boulange2021DamFlood,Brunner2023ReservoirDroughtFlood}. Together, the three-center gravimetric, terrain-moderator, and reservoir analyses establish that concentrated post-drought deluges reduce net water retention across both unmanaged hillslopes and managed river corridors.",
        r"Under static flood-control rule curves, one-to-two-day inflow surges therefore force operators to spill carryover water to protect downstream flood space\cite{Boulange2021DamFlood,Brunner2023ReservoirDroughtFlood}, showing that concentrated post-drought deluges reduce net retention across both unmanaged hillslopes and managed river corridors.",
        "s2_dam_tighten",
    )
    # Remove any remaining biological/vegetation token in Methods line 167? Check carefully:
    # Line 167 earlier had "without biological or vegetation-flux assumptions" -> ALREADY replaced above!
    assert_safe_write(mp).write_text(mt, encoding="utf-8")

    # --- 2. Supplementary_Information_NCC.tex ---
    sp_p = MS_DIR / "Supplementary_Information_NCC.tex"
    stx = sp_p.read_text(encoding="utf-8")
    stx = replace_exact(
        stx,
        r"\subsection*{Supplementary Note 5 | Native $\sim 300$-km GRACE footprint enforcement and physical GWSA isolation}",
        r"\subsection*{Supplementary Note 5 | Native $\sim 300$-km GRACE footprint enforcement and residual $\mathrm{GWSA}_{\mathrm{res}}$ estimation}",
        "si_note5_hdr",
    )
    stx = replace_exact(
        stx,
        r"constructed 196 contiguous Pfafstetter macro-basins $\geq 100{,}000\,\mathrm{km}^2$ (explicitly masking 122 smaller coastal watersheds) alongside 1,454 strictly non-overlapping $3^\circ\times 3^\circ$ land mascon blocks. Across CSR RL06.3, JPL RL06.3 CRI, and NASA GSFC RL06v2.0, subtracting strictly physical soil-moisture ($\mathrm{SMSA}$), snow-water equivalent ($\mathrm{SWEA}$), and surface-channel ($\mathrm{SWSA}$) storage anomalies confirms robust post-drought deluge retention losses",
        r"constructed 196 contiguous Pfafstetter macro-basins $\geq 100{,}000\,\mathrm{km}^2$ (masking 122 smaller coastal watersheds; funnel: 196 geometric $\rightarrow 194$ non-singleton FE in CPC $\rightarrow 192$ non-singleton FE in ERA5 4-layer) alongside 1,454 non-overlapping $3^\circ\times 3^\circ$ grid blocks. Across CSR RL06.3, JPL RL06.3 CRI, and NASA GSFC RL06v2.0, residual groundwater storage estimates ($\mathrm{GWSA}_{\mathrm{res}} = \mathrm{TWSA}-\mathrm{SMSA}-\mathrm{SWEA}-\mathrm{SWSA}$) with analytical error-propagated inverse-variance weighting ($\sigma_{\mathrm{TWSA}}^2+\sigma_{\mathrm{SMSA}}^2$) confirm robust post-drought deluge retention losses",
        "si_note5_body",
    )
    stx = replace_exact(
        stx,
        r"leaves 71.2\% of unpumped aquifers subsurface-depleted (Two-Way Well $+$ Calendar-Month FE controlling for $P_{\mathrm{mo}}$ and $\ln P_{\mathrm{mo}}$: $t = +2.09$, $P_{\mathrm{wild}} = 0.0428$; Supplementary Table~6, Supplementary Fig.~9).",
        r"leaves 71.2\% of low-irrigation reference aquifers ($\mathrm{ire}\leq 5\%$) subsurface-depleted (Two-Way Well $+$ Calendar-Month FE controlling for $P_{\mathrm{mo}}$ and $\ln P_{\mathrm{mo}}$: $t = +2.09$, $P_{\mathrm{wild}} = 0.0428$; corroborated in strict $\mathrm{ire}=0\%$, $n=504$ wells: 74.8\% unrecovered, $\Delta=+5.17$\,pp, $t=+1.92$, $P_{\mathrm{wild}}=0.0920$; Supplementary Table~6, Supplementary Fig.~9).",
        "si_note6_lowirr",
    )
    stx = replace_exact(
        stx,
        r"native daily subsurface drainage (\texttt{mrro}$-$\texttt{mrros}), pointing to",
        r"strictly unclamped native daily subsurface drainage (\texttt{mrro}$-$\texttt{mrros}; identical to $\max(0,\texttt{mrro}-\texttt{mrros})$ within $\leq 4\times 10^{-5}$ as \texttt{mrros}$>$\texttt{mrro} on $\leq 2.79\%$ of active spell-days), pointing to",
        "si_note7_unclamped",
    )
    stx = replace_exact(
        stx,
        r"and specific-yield-free 300-km GRACE $\mathrm{GWSA}$.",
        r"and specific-yield-free 300-km GRACE $\mathrm{GWSA}_{\mathrm{res}}$.",
        "si_note8_gwsa",
    )
    stx = replace_exact(
        stx,
        r"on 1,454 independent $3^\circ\times 3^\circ$ land blocks (\textbf{b}).",
        r"on 1,454 non-overlapping $3^\circ\times 3^\circ$ grid blocks (\textbf{b}).",
        "si_fig10_cap",
    )
    assert_safe_write(sp_p).write_text(stx, encoding="utf-8")

    # --- 3. Cover_Letter_NCC.tex ---
    cp = MS_DIR / "Cover_Letter_NCC.tex"
    ct = cp.read_text(encoding="utf-8")
    ct = ct.replace(r"December 14, 2026", r"December 15, 2026")
    ct = replace_exact(
        ct,
        r"across 196 macro-basins ($\geq 100{,}000\,\mathrm{km}^2$) and 1,454 independent $3^\circ\times 3^\circ$ blocks,",
        r"across 196 macro-basins ($\geq 100{,}000\,\mathrm{km}^2$; 194/192 non-singleton FE units) and 1,454 non-overlapping $3^\circ\times 3^\circ$ grid blocks,",
        "cl_blocks",
    )
    ct = replace_exact(
        ct,
        r"macro-scale isolated groundwater storage retention ($P_{\mathrm{wild}}=0.0020$). Across operational US Drought Monitor relief declarations (2000--2024), concentrated relief leaves 71.2\% of zero-to-low-irrigation reference boreholes subsurface-depleted ($P_{\mathrm{wild}}=0.0428$),",
        r"macro-scale residual groundwater storage retention ($\mathrm{GWSA}_{\mathrm{res}}$, $P_{\mathrm{wild}}=0.0020$). Across operational US Drought Monitor relief declarations (2000--2024), concentrated relief leaves 71.2\% of low-irrigation reference boreholes ($\mathrm{ire}\leq 5\%$; corroborated at $\mathrm{ire}=0\%$) subsurface-depleted ($P_{\mathrm{wild}}=0.0428$),",
        "cl_gwsa_lowirr",
    )
    ct = replace_exact(
        ct,
        r"confirms that anthropogenic warming has already sharpened post-drought deluges after controlling for ENSO, PDO, and IOD.",
        r"confirms robust climate-mode-adjusted trends and temperature-associated sharpening of post-drought deluges after controlling for ENSO, PDO, and IOD.",
        "cl_temp_assoc",
    )
    assert_safe_write(cp).write_text(ct, encoding="utf-8")
    print("    [OK] Calibrated Main_Manuscript_NCC.tex, Supplementary_Information_NCC.tex & Cover_Letter_NCC.tex.")


def run_step(cmd: List[str], label: str) -> None:
    print(f"\n>>> [Script 50 Render] {label}: {' '.join(cmd)}")
    t0 = time.time()
    env = os.environ.copy()
    for ek in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        env[ek] = "4"
    proc = subprocess.run(cmd, cwd=str(WORKSPACE_ROOT), env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"Step '{label}' failed with exit code {proc.returncode}")
    print(f"    [OK] {label} completed in {time.time() - t0:.1f}s")


def verify_source_data_zero_nans() -> None:
    xlsx_p = P8_DIR / "Source_Data.xlsx"
    wb = openpyxl.load_workbook(xlsx_p, read_only=True)
    names = wb.sheetnames
    wb.close()
    total_rows = 0
    for sn in names:
        df = pd.read_excel(xlsx_p, sheet_name=sn)
        nans = int(df.isna().sum().sum())
        assert nans == 0, f"Found {nans} NaNs in Source_Data.xlsx tab '{sn}'!"
        total_rows += len(df)
    print(f"    [QC PASS] Source_Data.xlsx verified: {len(names)} tabs, {total_rows:,} rows, 0 NaNs!")


def main() -> None:
    ap = argparse.ArgumentParser(description="Phase 10 Script 50: Calibrate text/tables/figures and re-render.")
    ap.add_argument("--skip-render", action="store_true", help="Only patch scripts, tables, and TeX without re-rendering figures")
    args = ap.parse_args()

    t0 = time.time()
    patch_figure_scripts()
    update_tables_latex()
    update_manuscript_si_cover_tex()

    if not args.skip_render:
        # Sequential isolated subprocesses so OS reclaims 100% RAM after each render!
        run_step([PYTHON_BIN, "src/44_phase9_render_6_map_led_main_figures.py", "--figs", "2"], "Re-render Fig. 2 (GWSA_res & non-overlapping 3x3)")
        run_step([PYTHON_BIN, "src/44_phase9_render_6_map_led_main_figures.py", "--figs", "3"], "Re-render Fig. 3 (low-irrigation reference)")
        run_step([PYTHON_BIN, "src/45_phase9_render_map_rich_ed_and_bugfree_si_figures.py", "--part", "ed"], "Re-render Extended Data Figs (incl. ED_Fig5)")
        run_step([PYTHON_BIN, "src/45_phase9_render_map_rich_ed_and_bugfree_si_figures.py", "--part", "xlsx"], "Refresh Source_Data.xlsx (34 tabs, 0 NaNs)")
        verify_source_data_zero_nans()

    gc.collect()
    print(f"\n>>> [Phase 10 - Script 50 COMPLETE in {time.time() - t0:.1f}s]")


if __name__ == "__main__":
    main()
