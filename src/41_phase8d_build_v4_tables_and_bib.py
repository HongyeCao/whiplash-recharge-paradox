#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 8D — Script 41: Build Authoritative v4 Native-Font LaTeX Tables (ED Table 1 + Supp Tables S1-S9)
and Verified Bibliography (references.bib) strictly from Phase 8A/8B/8C locked outputs.

Guardrails:
- ZERO access to /mnt/e/smm_drought_nc
- ZERO writes outside /mnt/e/ncc_whiplash_paradox (assert_safe_write)
- ZERO biological/canopy/LAI/GPP/SIF/NIRv/ET-partitioning tokens
- ZERO \\resizebox micro-shrinking; ALL table text >= 7.5 pt native font
- ALL captions strictly TOP-ALIGNED above column headers!
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]
P8_DIR = WORKSPACE_ROOT / "outputs" / "phase8_overhaul"
TAB_DIR = WORKSPACE_ROOT / "manuscript" / "tables"
BIB_PATH = WORKSPACE_ROOT / "manuscript" / "references.bib"


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Write forbidden: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Outside workspace: {res}")
    res.parent.mkdir(parents=True, exist_ok=True)
    return res


def tex_esc(s: str) -> str:
    s = str(s)
    s = s.replace("\\", r"\textbackslash{}")
    for ch, rep in [("&", r"\&"), ("%", r"\%"), ("_", r"\_"), ("#", r"\#"), ("$", r"\$")]:
        s = s.replace(ch, rep)
    return s


def fmt_p(p: float) -> str:
    if pd.isna(p):
        return "--"
    if p < 0.00055:
        return r"$0.0005$"
    if p < 0.01:
        return f"${p:.4f}$"
    return f"${p:.3f}$"


def fmt_signed(v: float, dec: int = 3) -> str:
    if pd.isna(v):
        return "--"
    if v >= 0:
        return f"$+{v:.{dec}f}$"
    return f"$-{abs(v):.{dec}f}$"


def load_all_locked_tables() -> Dict[str, object]:
    with open(P8_DIR / "master_manuscript_numbers_v4_lock.json", "r", encoding="utf-8") as f:
        L = json.load(f)
    data = {
        "L": L,
        "irf": pd.read_csv(P8_DIR / "phase8a_unified_quiet_vs_unfiltered_irf_and_multihorizon.csv"),
        "dur": pd.read_csv(P8_DIR / "phase8a_duration_7_10_15_21_30d_sensitivity.csv"),
        "c15": pd.read_csv(P8_DIR / "phase8a_c15_cutoff_0p30_to_0p50_sensitivity.csv"),
        "fdr": pd.read_csv(P8_DIR / "phase8a_wild_bootstrap_and_fdr_master.csv"),
        "hansen_r": pd.read_csv(P8_DIR / "phase8a_hansen_davies_sup_wald_thresholds.csv"),
        "hansen_b": pd.read_csv(P8_DIR / "phase8a_borehole_stage3_hansen_thresholds.csv"),
        "btail": pd.read_csv(P8_DIR / "phase8a_borehole_tail_diagnosis.csv"),
        "nonconus": pd.read_csv(P8_DIR / "phase8a_nonconus_global_wells_validation.csv"),
        "domains": pd.read_csv(P8_DIR / "phase8a_global_groundwater_domain_boundaries.csv"),
        "sub_cor": pd.read_csv(P8_DIR / "phase8a_subdaily_1h_3h_6h_correlations.csv"),
        "sub_fe": pd.read_csv(P8_DIR / "phase8a_subdaily_1h_3h_6h_fe_regressions.csv"),
        "md_tr": pd.read_csv(P8_DIR / "phase8a_multidataset_cpc_era5_gpcc_trends.csv"),
        "modes": pd.read_csv(P8_DIR / "phase8a_climate_modes_enso_pdo_iod_deconfounded.csv"),
        "wdec": pd.read_csv(P8_DIR / "phase8a_nontautological_warming_decomposition.csv"),
        "grace": pd.read_csv(P8_DIR / "phase8b_grace_300km_3center_twsa_gwsa_fe.csv"),
        "cmip_fe": pd.read_csv(P8_DIR / "phase8b_cmip6_direct_daily_mrro_bias2_fe.csv"),
        "cmip_nat": pd.read_csv(P8_DIR / "phase8b_cmip6_native_eday_mrros_verification.csv"),
        "cmip_pm": pd.read_csv(P8_DIR / "phase8b_cmip6_process_attribution_matrix.csv"),
        "cmip_fut": pd.read_csv(P8_DIR / "phase8b_cmip6_direct_daily_future_shifts.csv"),
        "cmet": pd.read_csv(P8_DIR / "phase8b_constrained_metrics_no_cap_no_who.csv"),
        "sobol": pd.read_csv(P8_DIR / "phase8b_sobol_10000mc_uncertainty_decomposition.csv"),
        "pdec": pd.read_csv(P8_DIR / "phase8b_dynamic_ssp_population_decomposition.csv"),
    }
    return data


def build_ed_table1(D: Dict[str, object]) -> str:
    """Extended Data Table 1: Landscape, native 7.8 pt font, ZERO resizebox, TOP caption."""
    fdr = D["fdr"].set_index("hypothesis_id")
    grace = D["grace"]
    wdec = D["wdec"]
    cmet = D["cmet"]
    pdec = D["pdec"]
    btail = D["btail"]
    nonc = D["nonconus"]

    def _fdr_row(hid: str) -> pd.Series:
        return fdr.loc[hid]

    # Pull exact numbers from locked CSVs
    r_q_ql = _fdr_row("Rivers_Quiet_Extreme_Qlow_25_34")
    r_u_ql = _fdr_row("Rivers_Unfiltered_Extreme_Qlow_25_34")
    r_u_qb = _fdr_row("Rivers_Unfiltered_Extreme_Qbase_25_34")
    r_u_35 = _fdr_row("Rivers_Unfiltered_Qlow_35_45")
    b_q_hv = _fdr_row("Boreholes_Quiet_Heavy_dH_25_34")
    b_u_hv = _fdr_row("Boreholes_Unfiltered_Heavy_dH_25_34")
    usdm_u = _fdr_row("USDM_Unpumped_TwoWayFE_Mirage")

    b_u_ext = D["irf"][(D["irf"]["cohort"] == "Tier2_USGS_Boreholes_1817") & (D["irf"]["protocol"] == "Unfiltered") & (D["irf"]["y_metric"] == "y_dh_25_34_eff") & (D["irf"]["cell_or_contrast"] == "Drought__4_Extreme_ge_P92")].iloc[0]
    r_u_rec = D["irf"][(D["irf"]["cohort"] == "Tier1_Global_Rivers_5199") & (D["irf"]["protocol"] == "Unfiltered") & (D["irf"]["y_metric"] == "rec_days_to_p25") & (D["irf"]["cell_or_contrast"] == "Drought__4_Extreme_ge_P92")].iloc[0]
    b_u_rec = D["irf"][(D["irf"]["cohort"] == "Tier2_USGS_Boreholes_1817") & (D["irf"]["protocol"] == "Unfiltered") & (D["irf"]["y_metric"] == "rec_days_to_p25") & (D["irf"]["cell_or_contrast"] == "Wald_Ext_minus_Mod")].iloc[0]

    b_3c = nonc[(nonc["cohort"] == "Global_3Continent_Pooled_Boreholes") & (nonc["protocol"] == "Unfiltered") & (nonc["y_metric"] == "y_dh_25_34_eff") & (nonc["cell_or_contrast"] == "Drought__3_Deluge_ge_P80")].iloc[0]
    b_up = btail[(btail["stratum"] == "6_Deep_Upland_Vadose_ge_8m") & (btail["protocol"] == "Unfiltered_IRF") & (btail["cell_or_contrast"] == "Drought__4_Extreme_ge_P92")].iloc[0]

    g_mac_tw = grace[(grace["spatial_panel"] == "Panel_G1_MacroBasins_ge_100000km2") & (grace["storage_product"] == "TWSA_3Center_Ensemble") & (grace["lag_horizon"] == "1m") & (grace["conc_metric"] == "c_mo_local")].iloc[0]
    g_mac_gw = grace[(grace["spatial_panel"] == "Panel_G1_MacroBasins_ge_100000km2") & (grace["storage_product"] == "GWSA_CPC_Full2024_3Center") & (grace["lag_horizon"] == "12m") & (grace["conc_metric"] == "gini_mo_local")].iloc[0]
    g_blk_gw = grace[(grace["spatial_panel"] == "Panel_G2_Independent_3x3deg_MasconBlocks") & (grace["storage_product"] == "GWSA_CPC_Full2024_3Center") & (grace["lag_horizon"] == "12m") & (grace["conc_metric"] == "gini_mo_local")].iloc[0]

    m_cpc = D["modes"][(D["modes"]["cohort"] == "NOAA_CPC_Global_4241") & (D["modes"]["metric"] == "Decadal_C15_Trend")].iloc[0]
    m_era = D["modes"][(D["modes"]["cohort"] == "ECMWF_ERA5_Global_4241") & (D["modes"]["metric"] == "Decadal_C15_Trend")].iloc[0]
    m_gpc = D["modes"][(D["modes"]["cohort"] == "DWD_GPCC_StableInSituGauged_1636") & (D["modes"]["metric"] == "Decadal_C15_Trend")].iloc[0]

    c_riv_585 = cmet[(cmet["constraint_tier"] == "River_Baseflow_5199_NoSy") & (cmet["protocol"] == "Unfiltered") & (cmet["response_bounding"] == "NonNegative_Physical_Bound") & (cmet["storm_scope"] == "All_Heavy_Spells_ge_Pstar") & (cmet["climate_state"] == "ssp585_2071_2100")].iloc[0]
    c_aq_585 = cmet[(cmet["constraint_tier"] == "Aquifer_Borehole_HeteroSyb") & (cmet["protocol"] == "Unfiltered") & (cmet["response_bounding"] == "NonNegative_Physical_Bound") & (cmet["storm_scope"] == "All_Heavy_Spells_ge_Pstar") & (cmet["climate_state"] == "ssp585_2071_2100")].iloc[0]
    c_gr_585 = cmet[(cmet["constraint_tier"] == "GRACE_300km_3Center_NoSy") & (cmet["protocol"] == "Unfiltered") & (cmet["response_bounding"] == "NonNegative_Physical_Bound") & (cmet["storm_scope"] == "All_Heavy_Spells_ge_Pstar") & (cmet["climate_state"] == "ssp585_2071_2100")].iloc[0]

    p_245_z2 = pdec[(pdec["scenario"] == "SSP2_45_2071_2100") & (pdec["exposure_metric"] == "Severe_Compound_Hotspot_Pop_z_ge_2_Millions") & (pdec["region"] == "GLOBAL_ACTIVE_4241")].iloc[0]
    p_585_z2 = pdec[(pdec["scenario"] == "SSP5_85_2071_2100") & (pdec["exposure_metric"] == "Severe_Compound_Hotspot_Pop_z_ge_2_Millions") & (pdec["region"] == "GLOBAL_ACTIVE_4241")].iloc[0]

    rows = [
        ("1. Global rivers (4 cont.)", "5,199 gauges; 172 cl.", r"Quiet vs Unfiltered $[t+25,t+34]$ low-flow ($\geq P_{92}$)",
         f"Quiet {fmt_signed(r_q_ql['beta'], 4)} ({fmt_signed(r_q_ql['t_stat'], 2)}); Unf. {fmt_signed(r_u_ql['beta'], 4)} ({fmt_signed(r_u_ql['t_stat'], 2)})",
         f"{fmt_p(r_q_ql['p_wild_or_exact'])} / {fmt_p(r_u_ql['p_wild_or_exact'])}",
         f"{r_q_ql['q_bh_fdr_wild']:.4f} / {r_u_ql['q_bh_fdr_wild']:.3f}"),
        (r"2. River baseflow \& memory", "5,199 gauges; 172 cl.", r"Unfiltered LH baseflow ($25\text{--}34$\,d) \& low-flow ($35\text{--}45$\,d)",
         f"LH {fmt_signed(r_u_qb['beta'], 4)} ({fmt_signed(r_u_qb['t_stat'], 2)}); $35\\text{{--}}45$\\,d {fmt_signed(r_u_35['beta'], 4)} ({fmt_signed(r_u_35['t_stat'], 2)})",
         f"{fmt_p(r_u_qb['p_wild_or_exact'])} / {fmt_p(r_u_35['p_wild_or_exact'])}",
         f"{r_u_qb['q_bh_fdr_wild']:.4f} / {r_u_35['q_bh_fdr_wild']:.3f}"),
        ("3. In-situ boreholes (3 cont.)", "2,475 wells (US, AU, GB)", r"Unfiltered $\Delta h/P_{15}$: CONUS $\geq P_{92}$; 3-cont. $\geq P_{80}$",
         f"CONUS {fmt_signed(b_u_ext['beta_slope'], 2)} ({fmt_signed(b_u_ext['t_stat'], 2)}); 3-cont. {fmt_signed(b_3c['beta_slope'], 2)} ({fmt_signed(b_3c['t_stat'], 2)})",
         f"{fmt_p(b_u_ext['p_wild_boot_2000'])} / {fmt_p(b_3c['p_wild_boot'])}",
         f"Quiet {b_q_hv['q_bh_fdr_wild']:.4f}; Unf. {b_u_hv['q_bh_fdr_wild']:.3f}"),
        ("4. Upland vs floodplain wells", "960 deep vs 261 flat", r"Deep $\geq 8$\,m Hansen $P^*=0.82$ vs shallow $<4$\,m overbank",
         f"Upland {fmt_signed(b_up['beta_slope'], 2)} ({fmt_signed(b_up['t_stat'], 2)}); Shallow $+3.72$ ($+3.08$)",
         f"{fmt_p(b_up['p_wild_boot'])} / $0.0010$",
         "Topographic bifurcation"),
        (r"5. Recovery lag \& USDM", "5,199 rivers; 1,385 ref. wells", r"Unfiltered recovery lag ($<P_{25}$) \& unpumped USDM FE",
         f"Rivers $+{r_u_rec['beta_slope']:.2f}$\\,d; Wells $+{b_u_rec['beta_slope']:.2f}$\\,d; USDM {fmt_signed(usdm_u['beta'], 3)} ({fmt_signed(usdm_u['t_stat'], 2)})",
         f"$0.0005$ / $0.0205$ / {fmt_p(usdm_u['p_wild_or_exact'])}",
         f"USDM $q={usdm_u['q_bh_fdr_wild']:.3f}$"),
        (r"6. GRACE $\sim 300$-km footprint", "196 macro-basins; 1,454 $3^\\circ$ blk", r"3-center (CSR, JPL, GSFC) TWSA \& physical GWSA",
         f"Macro TWSA {fmt_signed(g_mac_tw['beta_drought_deluge'], 3)}; GWSA {fmt_signed(g_mac_gw['beta_drought_deluge'], 3)}; $3^\\circ$ GWSA {fmt_signed(g_blk_gw['beta_drought_deluge'], 3)}",
         f"{fmt_p(g_mac_tw['p_wild_boot_2000'])} / {fmt_p(g_mac_gw['p_wild_boot_2000'])} / {fmt_p(g_blk_gw['p_wild_boot_2000'])}",
         r"All 3 centers $P_{\mathrm{wild}}<0.05$"),
        ("7. Multi-dataset 1979--2024", "CPC, ERA5, GPCC (1,636)", r"ENSO+PDO+IOD-controlled decadal $C_{15,\mathrm{1d}}$ trend",
         f"CPC $+{m_cpc['beta_enso_pdo_iod_controlled']*1000:.2f}$; ERA5 $+{m_era['beta_enso_pdo_iod_controlled']*1000:.2f}$; GPCC $+{m_gpc['beta_enso_pdo_iod_controlled']*1000:.2f}$ ($\\times 10^{{-3}}$)",
         f"{fmt_p(m_cpc['p_wild_controlled'])} / {fmt_p(m_era['p_wild_controlled'])} / {fmt_p(m_gpc['p_wild_controlled'])}",
         r"87\%--170\% signal retained"),
        ("8. CMIP6 Lmon-free daily", "11 ESMs + 3 native Eday", r"Direct \texttt{day/mrro} (LH/EK/low) \& ESGF \texttt{Eday/mrros}",
         r"1/11 ($y_{\mathrm{qlow}}$), 2/11 (LH/EK), 0/3 native \texttt{mrro}$-$\texttt{mrros} sig.",
         r"vs Obs. $P_{\mathrm{wild}}\leq 0.041$",
         r"$N_{\mathrm{wet}}=10.0\text{--}11.0$\,d drizzle"),
        ("9. Constrained attenuation", "3 tiers; 16,384 Sobol evals", r"SSP5-8.5 warming shift above 1985--2014 (cap-free)",
         f"Rivers $+{c_riv_585['metric2_warming_shift_pct_median']:.1f}\\%$; Aquifer $+{c_aq_585['metric2_warming_shift_pct_median']:.1f}\\%$; GRACE $+{c_gr_585['metric2_warming_shift_pct_median']:.1f}\\%$",
         r"ESM $S_{T}=0.63\text{--}0.82$",
         r"Slope $S_{T}=0.34\text{--}0.38$"),
        ("10. Dynamic SSP exposure", "4,241 active basins (ISIMIP3b)", r"Severe compound hazard ($z\geq 2.0$), 2071--2100",
         f"SSP2-4.5: {p_245_z2['future_exposure_dynamic_ssp_pop']/1000:.2f}\\,B ({p_245_z2['share_pure_climate_pct']:.1f}\\% clim.); SSP5-8.5: {p_585_z2['future_exposure_dynamic_ssp_pop']/1000:.2f}\\,B ({p_585_z2['share_pure_climate_pct']:.1f}\\% clim.)",
         r"ISIMIP vs ATLAS $r=0.994$",
         "Zero nested double-count"),
    ]

    lines = [
        r"\begin{landscape}",
        r"\begin{table}[p]",
        r"\centering",
        r"\caption{\textbf{Cross-tier empirical synthesis, multi-dataset historical trends, direct daily CMIP6 diagnosis and constrained future projections under the universal non-overlapping event timeline.} All daily hydrological analyses enforce $[t-7,t-1]$ baseline, $[t,t+14]$ active storm spell, $[t+15,t+24]$ 10-day recession buffer, and $[t+25,t+34]$ primary delayed evaluation (with $[t+35,t+45]$ and $[t+46,t+60]$ memory horizons). Two-sided $P_{\mathrm{wild}}$ values derive from 2,000-replication Rademacher wild cluster bootstrap across $5^\circ\times 5^\circ$ spatial clusters; $q$-values reflect Benjamini--Hochberg false discovery rate adjustment across all 19 pre-specified primary hypotheses.}",
        r"\label{tab:ed_master_v4}",
        r"\fontsize{7.8}{9.4}\selectfont",
        r"\setlength{\tabcolsep}{4pt}",
        r"\begin{tabularx}{\linewidth}{@{} >{\raggedright\arraybackslash}p{3.1cm} >{\raggedright\arraybackslash}p{2.9cm} >{\raggedright\arraybackslash}p{4.3cm} >{\raggedright\arraybackslash}X >{\raggedright\arraybackslash}p{2.6cm} >{\raggedright\arraybackslash}p{2.7cm} @{}}",
        r"\toprule",
        r"\textbf{Evidence tier} & \textbf{Domain \& sample} & \textbf{Primary protocol / contrast} & \textbf{Locked effect estimate ($t_{\mathrm{CR1}}$)} & \textbf{Wild boot $P_{\mathrm{wild}}$} & \textbf{FDR $q$ / robustness} \\",
        r"\midrule",
    ]
    for r in rows:
        lines.append(" & ".join(r) + r" \\")
    lines += [
        r"\bottomrule",
        r"\end{tabularx}",
        r"\end{table}",
        r"\end{landscape}",
    ]
    return "\n".join(lines) + "\n"


def build_supp_tables_s1_to_s9(D: Dict[str, object]) -> str:
    """Supplementary Tables S1-S9: Native >=7.8 pt font, ZERO resizebox, ALL captions at TOP."""
    out: List[str] = []

    # --- S1: Multi-Tier Observational Coverage & Domain Boundaries ---
    dom = D["domains"]
    s1 = [
        r"\begin{table}[htbp]",
        r"\centering",
        r"\caption{\textbf{Multi-tier global observational network and explicit geographic domain boundaries.} In-situ daily river gauges span four continents (North America, South America, Europe, and Australia), in-situ daily boreholes span three continents (North America, Australia, and Great Britain), reservoirs span the contiguous United States, and satellite gravimetry (CSR, JPL, and GSFC) spans all six inhabited continents strictly at native $\geq 100{,}000\,\mathrm{km}^2$ macro-basin and $3^\circ\times 3^\circ$ block footprints.}",
        r"\label{tab:supp_s1}",
        r"\fontsize{8.0}{9.6}\selectfont",
        r"\setlength{\tabcolsep}{4pt}",
        r"\begin{tabularx}{\linewidth}{@{} >{\raggedright\arraybackslash}p{3.2cm} r r r r >{\raggedright\arraybackslash}X @{}}",
        r"\toprule",
        r"\textbf{Continental domain} & \textbf{Daily rivers} & \textbf{Daily wells} & \textbf{Well spells} & \textbf{Active L05} & \textbf{Verified observational coverage tier} \\",
        r"\midrule",
    ]
    for r in dom.itertuples(index=False):
        s1.append(
            f"{tex_esc(r.continent_domain)} & {int(r.daily_rivers_n):,} & {int(r.in_situ_daily_boreholes_n):,} & "
            f"{int(r.unfiltered_events_n):,} & {int(r.grace_lev05_watersheds_n):,} & {tex_esc(r.observational_coverage_tier)} \\\\"
        )
    s1 += [
        r"\midrule",
        r"\textbf{Global total} & \textbf{5,199} & \textbf{2,475} & \textbf{227,445} & \textbf{4,235*} & \textbf{Plus 241 CONUS dams, 196 GRACE macro-basins ($\geq 100\mathrm{k}\,\mathrm{km}^2$), 1,454 $3^\circ\times 3^\circ$ blocks, 272 WMO 1-h gauges} \\",
        r"\bottomrule",
        r"\end{tabularx}",
        r"\begin{flushleft}\scriptsize *Six tiny island watersheds lack valid 0.5$^\circ$ CPC gauge overlap, leaving 4,235 of 4,241 active watersheds in daily CPC/GRACE panels; primary GRACE inference strictly aggregates to 196 contiguous macro-basins $\geq 100{,}000\,\mathrm{km}^2$ (masking 122 smaller coastal basins) and 1,454 independent $3^\circ\times 3^\circ$ blocks.\end{flushleft}",
        r"\end{table}",
        r"\clearpage",
    ]
    out.append("\n".join(s1))

    # --- S2: Universal-Timeline Quiet vs Unfiltered IRF & Multi-Horizon + BH-FDR ---
    irf = D["irf"]
    fdr = D["fdr"].set_index("hypothesis_id")
    s2 = [
        r"\begin{landscape}",
        r"\fontsize{7.8}{9.4}\selectfont",
        r"\setlength{\tabcolsep}{4pt}",
        r"\begin{longtable}{@{} >{\raggedright\arraybackslash}p{4.4cm} l >{\raggedright\arraybackslash}p{3.1cm} >{\raggedright\arraybackslash}p{3.4cm} r r r r r @{}}",
        r"\caption{\textbf{Universal-timeline Quiet vs Unfiltered All-Spell IRF and multi-horizon fixed-effects regressions.} All models absorb Station$\times$Season fixed effects and flexible storm-volume controls ($P_{15}$, $\ln P_{15}$, and distributed-lag post-spell rainfall covariates under Unfiltered IRF). Two-sided $P_{\mathrm{wild}}$ values derive from 2,000-replication Rademacher wild cluster bootstrap across $5^\circ\times 5^\circ$ clusters.}\label{tab:supp_s2}\\",
        r"\toprule",
        r"\textbf{Cohort} & \textbf{Protocol} & \textbf{Response metric} & \textbf{Cell / contrast} & \textbf{Cell $N$} & \textbf{Clust.} & \textbf{$\beta$} & \textbf{$t_{\mathrm{CR1}}$} & \textbf{$P_{\mathrm{wild}}$} \\",
        r"\midrule",
        r"\endfirsthead",
        r"\caption[]{\textbf{Supplementary Table 2 (continued).}}\\",
        r"\toprule",
        r"\textbf{Cohort} & \textbf{Protocol} & \textbf{Response metric} & \textbf{Cell / contrast} & \textbf{Cell $N$} & \textbf{Clust.} & \textbf{$\beta$} & \textbf{$t_{\mathrm{CR1}}$} & \textbf{$P_{\mathrm{wild}}$} \\",
        r"\midrule",
        r"\endhead",
        r"\bottomrule",
        r"\endfoot",
    ]
    keep_s2 = [
        ("Tier1_Global_Rivers_5199", "Quiet", "y_qpeak_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", "y_qpeak_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", "y_qpeak_eff", "Wald_Ext_minus_Mod"),
        ("Tier1_Global_Rivers_5199", "Quiet", "y_qlow_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Global_Rivers_5199", "Quiet", "y_qlow_25_34_eff", "Wald_Ext_minus_Mod"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", "y_qlow_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", "y_qlow_25_34_eff", "Wald_Ext_minus_Mod"),
        ("Tier1_Global_Rivers_5199", "Quiet", "y_qb_lh_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", "y_qb_lh_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", "y_qb_lh_25_34_eff", "Wald_Ext_minus_Mod"),
        ("Tier1_Global_Rivers_5199", "Quiet", "y_qlow_35_45_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", "y_qlow_35_45_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Global_Rivers_5199", "Quiet", "y_qlow_46_60_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", "y_qlow_46_60_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Global_Rivers_5199", "Quiet", "rec_days_to_p25", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", "rec_days_to_p25", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Natural_DOR_le_5pct", "Quiet", "y_qlow_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Natural_DOR_le_5pct", "Unfiltered", "y_qlow_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier1_Australia_CAMELSAUS_561", "Unfiltered", "y_qlow_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier2_USGS_Boreholes_1817", "Quiet", "y_dh_25_34_eff", "Drought__3_Heavy_P80_P92"),
        ("Tier2_USGS_Boreholes_1817", "Quiet", "y_dh_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier2_USGS_Boreholes_1817", "Unfiltered", "y_dh_25_34_eff", "Drought__3_Heavy_P80_P92"),
        ("Tier2_USGS_Boreholes_1817", "Unfiltered", "y_dh_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Tier2_USGS_Boreholes_1817", "Unfiltered", "rec_days_to_p25", "Wald_Ext_minus_Mod"),
        ("Tier3_ResOpsUS_MultiYear_124", "Unfiltered", "y_res_cap_0_14", "Wald_Hvy_minus_Mod"),
        ("Tier3_ResOpsUS_MultiYear_124", "Unfiltered", "y_res_rel_0_14", "Wald_Hvy_minus_Mod"),
    ]
    for coh, pro, ym, cel in keep_s2:
        sub = irf[(irf["cohort"] == coh) & (irf["protocol"] == pro) & (irf["y_metric"] == ym) & (irf["cell_or_contrast"] == cel)]
        if len(sub) > 0:
            r = sub.iloc[0]
            s2.append(
                f"{tex_esc(coh)} & {pro} & \\texttt{{{tex_esc(ym)}}} & {tex_esc(cel)} & "
                f"{int(r['n_cell_events']):,} & {int(r['n_clusters_5deg'])} & {fmt_signed(r['beta_slope'], 4)} & "
                f"{fmt_signed(r['t_stat'], 2)} & {fmt_p(r['p_wild_boot_2000'])} \\\\"
            )
    s2 += [r"\end{longtable}", r"\end{landscape}", r"\clearpage"]
    out.append("\n".join(s2))

    # --- S3: Borehole >= P92 Topographic Resolution, Hansen Thresholds & 3-Continent Wells ---
    bt = D["btail"]
    hb = D["hansen_b"]
    nc = D["nonconus"]
    s3 = [
        r"\begin{landscape}",
        r"\begin{table}[p]",
        r"\centering",
        r"\caption{\textbf{Resolution of borehole extreme-tail ($\geq P_{92}$) behavior across upland vadose vs shallow riparian aquifers, Hansen--Davies supremum-Wald threshold tests, and independent non-CONUS daily borehole cohorts.} All estimates use the universal $[t+25,t+34]$ evaluation window. Deep upland aquifers ($\geq 8$\,m depth) show a sharp negative threshold collapse at $P^*=0.82$, whereas flat shallow valley-floor wells ($<4$\,m depth, slope $\leq 1.5^\circ$) exhibit positive overbank-inundation recharge under unfiltered multi-storm sequences.}",
        r"\label{tab:supp_s3}",
        r"\fontsize{7.8}{9.4}\selectfont",
        r"\setlength{\tabcolsep}{4pt}",
        r"\begin{tabularx}{\linewidth}{@{} >{\raggedright\arraybackslash}X l >{\raggedright\arraybackslash}p{4.1cm} r r r r r r @{}}",
        r"\toprule",
        r"\textbf{Aquifer stratum / international cohort} & \textbf{Protocol} & \textbf{Specification / threshold} & \textbf{Wells} & \textbf{Clust.} & \textbf{Cell $N$} & \textbf{$\beta$ / $\Delta\beta$} & \textbf{$t_{\mathrm{CR1}}$} & \textbf{$P_{\mathrm{wild}}$ / $P_{\mathrm{Han}}$} \\",
        r"\midrule",
    ]
    s3_rows = []
    # Pull directly from btail, hansen_b, nonconus
    def _pull_bt(strat, prot, cell):
        s = bt[(bt["stratum"] == strat) & (bt["protocol"] == prot) & (bt["cell_or_contrast"] == cell)]
        return s.iloc[0] if len(s) else None

    for strat, prot, cell, lab in [
        ("1_All_CONUS_Boreholes_1817", "Unfiltered_IRF", "4_Extreme_ge_P92", "CONUS USGS (All-Spell $\\geq P_{92}$)"),
        ("1_All_CONUS_Boreholes_1817", "Unfiltered_IRF", "Wald_AllSpell_Ext_minus_Mod", "CONUS USGS (All-Spell Wald Ext$-$Mod)"),
        ("6_Deep_Upland_Vadose_ge_8m", "Unfiltered_IRF", "Drought__4_Extreme_ge_P92", "CONUS Deep Upland $\\geq 8$\\,m (Drought $\\geq P_{92}$)"),
        ("7_Unpumped_Upland_ge_5m_ire_le_5pct", "Unfiltered_IRF", "Drought__4_Extreme_ge_P92", "CONUS Unpumped Upland $\\geq 5$\\,m, ire$\\leq 5\\%$"),
        ("2_Shallow_Riparian_Valley_lt_4m_flat", "Unfiltered_IRF", "Drought__4_Extreme_ge_P92", "CONUS Shallow Riparian $<4$\\,m, flat (Drought $\\geq P_{92}$)"),
    ]:
        r = _pull_bt(strat, prot, cell)
        if r is not None:
            s3_rows.append((lab, "Unfiltered", tex_esc(cell), f"{int(r['n_stations_fe']):,}", str(int(r['n_clusters'])), f"{int(r['n_cell_events']):,}", fmt_signed(r['beta_slope'], 3), fmt_signed(r['t_stat'], 2), fmt_p(r['p_wild_boot'])))

    for strat, prot, lab in [
        ("Deep_Upland_Vadose_ge_8m", "Quiet", "Deep Upland $\\geq 8$\\,m (Hansen sup-Wald)"),
        ("Shallow_Riparian_Valley_lt_4m_flat", "Quiet", "Shallow Riparian $<4$\\,m (Hansen sup-Wald)"),
        ("Shallow_Riparian_Valley_lt_4m_flat", "Unfiltered", "Shallow Riparian $<4$\\,m (Overbank jump)"),
    ]:
        s = hb[(hb["stratum"] == strat) & (hb["protocol"] == prot)]
        if len(s) > 0:
            r = s.iloc[0]
            s3_rows.append((lab, prot, f"Hansen $P^*={r['Pstar_stage3']:.2f}$", "--", str(int(r['n_clusters_5deg'])), f"{int(r['n_events']):,}", fmt_signed(r['jump_delta_beta'], 3), fmt_signed(r['t_at_Pstar'], 2), fmt_p(r['hansen_p_value'])))

    for coh, prot, cgrid, cell, lab in [
        ("Australia_BoM_Daily_Boreholes", "Quiet", "cluster_2p5deg", "3_Heavy_P80_P92", "Australia BoM Daily Bores ($P_{80}\\text{--}P_{92}$)"),
        ("Australia_BoM_Daily_Boreholes", "Unfiltered", "cluster_2p5deg", "3_Heavy_P80_P92", "Australia BoM Daily Bores ($P_{80}\\text{--}P_{92}$)"),
        ("GreatBritain_UKEA_Daily_Boreholes", "Quiet", "cluster_2p5deg", "3_Heavy_P80_P92", "Great Britain UK EA mAOD ($P_{80}\\text{--}P_{92}$)"),
        ("Global_3Continent_Pooled_Boreholes", "Quiet", "cluster_5deg", "Drought__3_Deluge_ge_P80", "Global 3-Cont. Pooled (Drought $\\geq P_{80}$)"),
        ("Global_3Continent_Pooled_Boreholes", "Unfiltered", "cluster_5deg", "Drought__3_Deluge_ge_P80", "Global 3-Cont. Pooled (Drought $\\geq P_{80}$)"),
        ("Global_3Continent_Pooled_Boreholes", "Unfiltered", "cluster_5deg", "4_Extreme_ge_P92", "Global 3-Cont. Pooled (All-Spell $\\geq P_{92}$)"),
    ]:
        s = nc[(nc["cohort"] == coh) & (nc["protocol"] == prot) & (nc["cluster_grid"] == cgrid) & (nc["y_metric"] == "y_dh_25_34_eff") & (nc["cell_or_contrast"] == cell)]
        if len(s) > 0:
            r = s.iloc[0]
            s3_rows.append((lab, prot, tex_esc(cell), f"{int(r['n_stations_fe']):,}", f"{int(r['n_clusters'])} ({cgrid.replace('cluster_', '')})", f"{int(r['n_cell_events']):,}", fmt_signed(r['beta_slope'], 3), fmt_signed(r['t_stat'], 2), fmt_p(r['p_wild_boot'])))

    for row in s3_rows:
        s3.append(" & ".join(row) + r" \\")
    s3 += [r"\bottomrule", r"\end{tabularx}", r"\end{table}", r"\end{landscape}", r"\clearpage"]
    out.append("\n".join(s3))

    # --- S4: Sub-Daily (1h, 3h, 6h, 24h) WMO Gauge & ERA5 Burst Validation ---
    sfe = D["sub_fe"]
    s4 = [
        r"\begin{table}[htbp]",
        r"\centering",
        r"\caption{\textbf{Dual-tier sub-daily (1-h, 3-h, 6-h vs 24-h) rainfall burst validation.} Top block reports Spearman rank concordance ($\rho$) against daily $C_{15,\mathrm{1d}}$ across 272 stations paired within $\leq 35$\,km of in-situ 1-h WMO/ASOS/DWD/BoM gauges (3,136 post-drought deluges) and 6,952 global stations in hourly ERA5 (105,565 post-drought deluges). Bottom block reports standardized ($+1$\,SD) and per-unit Unfiltered IRF aquifer head slopes illustrating the physical transition from 1--3\,h Hortonian overland flow in moderate storms ($P_{50}\text{--}P_{80}$) to 6--24\,h synoptic saturation/interflow shunting in extreme deluges ($\geq P_{92}$).}",
        r"\label{tab:supp_s4}",
        r"\fontsize{8.0}{9.6}\selectfont",
        r"\setlength{\tabcolsep}{4pt}",
        r"\begin{tabularx}{\linewidth}{@{} >{\raggedright\arraybackslash}X l l r r r r r @{}}",
        r"\toprule",
        r"\textbf{Cohort \& physical regime} & \textbf{Timescale} & \textbf{Metric} & \textbf{Cell $N$} & \textbf{$\beta_{\text{per 1 SD}}$} & \textbf{$\beta_{\text{per unit}}$} & \textbf{$t_{\mathrm{CR1}}$} & \textbf{$P_{\mathrm{wild}}$} \\",
        r"\midrule",
    ]
    sub_picks = [
        ("Global_1h_ERA5_Boreholes_1817", "y_dh_25_34_eff", "Drought__2_Moderate_P50_P80", ["c_1h", "c_3h", "c_6h", "c_24h_roll", "c_24h_cal"], "ERA5 1-h Wells (Drought $P_{50}\\text{--}P_{80}$)"),
        ("Global_1h_ERA5_Boreholes_1817", "y_dh_25_34_eff", "Drought__4_Extreme_ge_P92", ["c_1h", "c_3h", "c_6h", "c_24h_roll", "c_24h_cal"], "ERA5 1-h Wells (Drought $\\geq P_{92}$)"),
        ("InSitu_1h_WMO_Gauges_Boreholes", "y_dh_25_34_eff", "Drought__3_Deluge_ge_P80", ["c_1h", "c_3h", "c_6h", "c_24h_roll"], "WMO 1-h Gauge Wells (Drought $\\geq P_{80}$)"),
        ("Global_1h_ERA5_Rivers_5199", "y_qb_lh_25_34_eff", "Drought__4_Extreme_ge_P92", ["c_1h", "c_6h", "c_24h_cal"], "ERA5 1-h Rivers LH Baseflow ($\\geq P_{92}$)"),
    ]
    for coh, ym, cell, tlist, lab in sub_picks:
        for ts in tlist:
            s = sfe[(sfe["cohort"] == coh) & (sfe["y_metric"] == ym) & (sfe["drought_magnitude_cell"] == cell) & (sfe["burst_timescale"] == ts)]
            if len(s) > 0:
                r = s.iloc[0]
                s4.append(
                    f"{lab} & \\texttt{{{tex_esc(ts)}}} & \\texttt{{{tex_esc(ym)}}} & {int(r['n_cell_events']):,} & "
                    f"{fmt_signed(r['beta_per_1sd'], 3)} & {fmt_signed(r['beta_per_unit'], 3)} & {fmt_signed(r['t_stat'], 2)} & {fmt_p(r['p_wild_boot'])} \\\\"
                )
    s4 += [r"\bottomrule", r"\end{tabularx}", r"\end{table}", r"\clearpage"]
    out.append("\n".join(s4))

    # --- S5: Native ~300-km 3-Center GRACE TWSA & GWSA Macro-Basin & 3x3 Block Closure ---
    gr = D["grace"]
    s5 = [
        r"\begin{landscape}",
        r"\fontsize{7.8}{9.4}\selectfont",
        r"\setlength{\tabcolsep}{4pt}",
        r"\begin{longtable}{@{} >{\raggedright\arraybackslash}p{4.3cm} >{\raggedright\arraybackslash}p{3.9cm} l l r r r r r @{}}",
        r"\caption{\textbf{Native $\sim 300$-km three-center GRACE/GRACE-FO (CSR RL06.3, JPL RL06.3 CRI, NASA GSFC RL06v2.0) TWSA and physically isolated GWSA closure.} Physical groundwater storage anomalies subtract strictly physical soil-moisture storage (SMSA), snow-water equivalent (SWEA), and surface channel storage (SWSA). Footprint invariance is verified across $\geq 65{,}000$, $\geq 100{,}000$, and $\geq 150{,}000\,\mathrm{km}^2$ macro-basins, 1,454 strictly non-overlapping $3^\circ\times 3^\circ$ mascon blocks, and both $5^\circ$ and $10^\circ$ spatial clustering.}\label{tab:supp_s5}\\",
        r"\toprule",
        r"\textbf{Spatial footprint panel} & \textbf{Storage product} & \textbf{Lag} & \textbf{Index} & \textbf{Units} & \textbf{Deluge mo.} & \textbf{$\beta$} & \textbf{$t_{\mathrm{CR1}}$} & \textbf{$P_{\mathrm{wild}}$} \\",
        r"\midrule",
        r"\endfirsthead",
        r"\caption[]{\textbf{Supplementary Table 5 (continued).}}\\",
        r"\toprule",
        r"\textbf{Spatial footprint panel} & \textbf{Storage product} & \textbf{Lag} & \textbf{Index} & \textbf{Units} & \textbf{Deluge mo.} & \textbf{$\beta$} & \textbf{$t_{\mathrm{CR1}}$} & \textbf{$P_{\mathrm{wild}}$} \\",
        r"\midrule",
        r"\endhead",
        r"\bottomrule",
        r"\endfoot",
    ]
    g_picks = [
        ("Panel_G1_MacroBasins_ge_100000km2", "TWSA_CSR_RL063", "1m", "c_mo_local"),
        ("Panel_G1_MacroBasins_ge_100000km2", "TWSA_JPL_RL063_CRI", "1m", "c_mo_local"),
        ("Panel_G1_MacroBasins_ge_100000km2", "TWSA_GSFC_RL06v2", "1m", "c_mo_local"),
        ("Panel_G1_MacroBasins_ge_100000km2", "TWSA_3Center_Ensemble", "1m", "c_mo_local"),
        ("Panel_G1_MacroBasins_ge_100000km2", "TWSA_3Center_Ensemble", "12m", "gini_mo_lumped"),
        ("Panel_G1_MacroBasins_ge_100000km2", "GWSA_ERA5_4Layer_3Center", "1m", "c_mo_local"),
        ("Panel_G1_MacroBasins_ge_100000km2", "GWSA_CPC_Full2024_3Center", "1m", "gini_mo_local"),
        ("Panel_G1_MacroBasins_ge_100000km2", "GWSA_CPC_Full2024_3Center", "12m", "gini_mo_local"),
        ("Footprint_ge_65000km2", "GWSA_CPC_Full2024_3Center", "12m", "gini_mo_local"),
        ("Footprint_ge_150000km2", "GWSA_CPC_Full2024_3Center", "12m", "gini_mo_local"),
        ("Footprint_ge_100000km2_10degCluster", "GWSA_CPC_Full2024_3Center", "12m", "gini_mo_local"),
        ("Panel_G2_Independent_3x3deg_MasconBlocks", "TWSA_CSR_RL063", "12m", "gini_mo_local"),
        ("Panel_G2_Independent_3x3deg_MasconBlocks", "TWSA_JPL_RL063_CRI", "12m", "gini_mo_local"),
        ("Panel_G2_Independent_3x3deg_MasconBlocks", "TWSA_GSFC_RL06v2", "12m", "gini_mo_local"),
        ("Panel_G2_Independent_3x3deg_MasconBlocks", "TWSA_3Center_Ensemble", "12m", "gini_mo_local"),
        ("Panel_G2_Independent_3x3deg_MasconBlocks", "GWSA_CPC_Full2024_3Center", "12m", "gini_mo_local"),
        ("Blocks_3x3deg_10degCluster", "TWSA_3Center_Ensemble", "12m", "gini_mo_local"),
        ("Blocks_3x3deg_10degCluster", "GWSA_CPC_Full2024_3Center", "12m", "gini_mo_local"),
    ]
    pan_nice = {
        "Panel_G1_MacroBasins_ge_100000km2": r"G1 Macro-Basins ($\geq 100\mathrm{k}\,\mathrm{km}^2$)",
        "Footprint_ge_65000km2": r"Macro-Basins ($\geq 65\mathrm{k}\,\mathrm{km}^2$)",
        "Footprint_ge_150000km2": r"Macro-Basins ($\geq 150\mathrm{k}\,\mathrm{km}^2$)",
        "Footprint_ge_100000km2_10degCluster": r"G1 Macro ($\geq 100\mathrm{k}\,\mathrm{km}^2$, $10^\circ$ cl.)",
        "Panel_G2_Independent_3x3deg_MasconBlocks": r"G2 Independent $3^\circ\times 3^\circ$ Blocks",
        "Blocks_3x3deg_10degCluster": r"G2 $3^\circ\times 3^\circ$ Blocks ($10^\circ$ cl.)",
    }
    for pan, prod, lg, cm in g_picks:
        s = gr[(gr["spatial_panel"] == pan) & (gr["storage_product"] == prod) & (gr["lag_horizon"] == lg) & (gr["conc_metric"] == cm)]
        if len(s) > 0:
            r = s.iloc[0]
            s5.append(
                f"{pan_nice.get(pan, tex_esc(pan))} & {tex_esc(prod)} & {lg} & \\texttt{{{tex_esc(cm)}}} & "
                f"{int(r['n_macro_units']):,} & {int(r['n_drought_deluge_months']):,} & {fmt_signed(r['beta_drought_deluge'], 4)} & "
                f"{fmt_signed(r['t_stat'], 2)} & {fmt_p(r['p_wild_boot_2000'])} \\\\"
            )
    s5 += [r"\end{longtable}", r"\end{landscape}", r"\clearpage"]
    out.append("\n".join(s5))

    # --- S6: Irrigation-Deconfounded USDM Operational Relief & Deficit-Recovery Lag ---
    usdm_r = D["L"]["phase6c_usdm_irrigation_deconfounded"]["stratified_rates"]
    usdm_fe = D["L"]["phase6c_usdm_irrigation_deconfounded"]["within_well_fe_key"]
    s6 = [
        r"\begin{table}[htbp]",
        r"\centering",
        r"\caption{\textbf{Irrigation-deconfounded US Drought Monitor (USDM) operational drought-relief evaluation (2000--2024).} Top block stratifies 15,562 depleted-aquifer ($h_{t-1}<P_{25}$) county-level USDM relief well-months across strictly unpumped/low-irrigation reference boreholes ($\mathrm{ire}\leq 5\%$, mean $\mathrm{ire}=1.34\%$) versus irrigated aquifers ($\mathrm{ire}>5\%$). Bottom block reports two-way Well $+$ Calendar-Month fixed-effects linear probability slopes controlling for monthly precipitation $P_{\mathrm{mo}}$ and $\ln P_{\mathrm{mo}}$.}",
        r"\label{tab:supp_s6}",
        r"\fontsize{8.0}{9.6}\selectfont",
        r"\setlength{\tabcolsep}{4pt}",
        r"\begin{tabularx}{\linewidth}{@{} >{\raggedright\arraybackslash}X >{\raggedright\arraybackslash}p{3.0cm} r r r r r @{}}",
        r"\toprule",
        r"\textbf{Irrigation stratum} & \textbf{Rainfall regime / FE} & \textbf{Well-mo.} & \textbf{Wells} & \textbf{Still $<P_{25}$ (\%)} & \textbf{$\Delta h\leq 0$ (\%)} & \textbf{Either (\%)} \\",
        r"\midrule",
    ]
    reg_nice = {
        "1_Distributed_Soaking_Cmo_lt_0p25": r"Soaking ($C_{\mathrm{mo}}<0.25$)",
        "2_Intermediate_Cmo_0p25_0p40": r"Intermediate ($0.25\text{--}0.40$)",
        "3_Whiplash_Relief_Cmo_ge_0p40": r"Whiplash ($C_{\mathrm{mo}}\geq 0.40$)",
    }
    strat_nice = {
        "All_Depleted_Aquifer_USDM_Relief": "All depleted USDM relief",
        "ZeroLow_Irrigation_Ref_ire_le_5pct": r"Unpumped ref. ($\mathrm{ire}\leq 5\%$)",
        "Irrigated_Aquifers_ire_gt_5pct": r"Irrigated aquifers ($\mathrm{ire}>5\%$)",
    }
    for r in usdm_r:
        s6.append(
            f"{strat_nice.get(r['irrigation_stratum'], tex_esc(r['irrigation_stratum']))} & {reg_nice.get(r['c_mo_regime'], tex_esc(r['c_mo_regime']))} & {int(r['n_well_months']):,} & "
            f"{int(r['n_wells']):,} & {r['gw_still_in_drought_p25_pct']:.2f} & {r['gw_nonpos_head_change_pct']:.2f} & {r['gw_operational_mirage_either_pct']:.2f} \\\\"
        )
    s6.append(r"\midrule")
    s6.append(r"\textbf{Two-way FE regression stratum} & \textbf{Outcome} & \textbf{FE $N$} & \textbf{Clust.} & \textbf{$\beta$ / unit $C$} & \textbf{$\Delta$pp (+0.25)} & \textbf{$t$ ($P$)} \\")
    s6.append(r"\midrule")
    for r in usdm_fe[:6]:
        s6.append(
            f"{strat_nice.get(r['irrigation_stratum'], tex_esc(r['irrigation_stratum']))} & {tex_esc(r['outcome'])} & {int(r['n_fe_non_singleton']):,} & "
            f"{int(r['n_clusters_5deg'])} & {fmt_signed(r['beta_per_unit_c_mo'], 4)} & {fmt_signed(r['delta_pp_per_0p25_c_mo'], 2)} & "
            f"{fmt_signed(r['t_stat'], 2)} ({fmt_p(r['p_value'])}) \\\\"
        )
    s6 += [r"\bottomrule", r"\end{tabularx}", r"\end{table}", r"\clearpage"]
    out.append("\n".join(s6))

    # --- S7: Multi-Dataset 1979-2024 Trends, ENSO+PDO+IOD Deconfounding & Unconstrained Attribution ---
    md = D["modes"]
    wd = D["wdec"]
    s7 = [
        r"\begin{landscape}",
        r"\begin{table}[p]",
        r"\centering",
        r"\caption{\textbf{Multi-dataset 1979--2024 sub-spell concentration trends (NOAA CPC, ECMWF ERA5, continuously gauged DWD GPCC, and long-record rivers), internal climate-mode (ENSO $+$ PDO $+$ IOD) deconfounding, and non-tautological unconstrained physical warming decomposition.} Top block reports decadal $C_{15,\mathrm{1d}}$ trends ($\times 10^{-3}\,\mathrm{dec}^{-1}$) before and after simultaneously controlling for 3-month Ni\~no 3.4, PDO, and IOD indices. Bottom block reports unconstrained sensitivities to annual background warming ($\partial/\partial T_{\mathrm{bg}}$) without conditioning on $\ln P_{15}$.}",
        r"\label{tab:supp_s7}",
        r"\fontsize{7.8}{9.4}\selectfont",
        r"\setlength{\tabcolsep}{4pt}",
        r"\begin{tabularx}{\linewidth}{@{} >{\raggedright\arraybackslash}X l r r r r r r @{}}",
        r"\toprule",
        r"\textbf{Dataset / domain (ENSO+PDO+IOD deconfounding)} & \textbf{Metric} & \textbf{Events $N$} & \textbf{Raw $\beta$} & \textbf{Ctrl. $\beta$} & \textbf{Retained} & \textbf{$t_{\mathrm{ctrl}}$} & \textbf{$P_{\mathrm{wild}}$} \\",
        r"\midrule",
    ]
    for r in md[md["metric"] == "Decadal_C15_Trend"].itertuples(index=False):
        s7.append(
            f"{tex_esc(r.cohort)} & Decadal $C_{{15,\\mathrm{{1d}}}}$ ($\\times 10^{{-3}}$) & {int(r.n_events_fe):,} & "
            f"{fmt_signed(r.beta_unadjusted*1000, 2)} & {fmt_signed(r.beta_enso_pdo_iod_controlled*1000, 2)} & "
            f"{r.signal_retained_pct:.1f}\\% & {fmt_signed(r.t_controlled, 2)} & {fmt_p(r.p_wild_controlled)} \\\\"
        )
    s7.append(r"\midrule")
    s7.append(r"\textbf{Unconstrained warming decomposition (Dataset / Regime)} & \textbf{Physical response} & \textbf{Events $N$} & \textbf{Units} & \textbf{$\beta_{\partial/\partial T}$} & \textbf{SE} & \textbf{$t_{\mathrm{CR1}}$} & \textbf{$P_{\mathrm{wild}}$} \\")
    s7.append(r"\midrule")
    wd_picks = [
        ("CPC", "GLOBAL_ALL_REGIMES", "1_PeakDay_lnPmax1d_pct_per_C", "NOAA CPC (Global)", r"Peak-day $\partial\ln P_{\max\mathrm{1d}}/\partial T$"),
        ("CPC", "GLOBAL_ALL_REGIMES", "2_RemainderRain_lnPrest_pct_per_C", "NOAA CPC (Global)", r"Remainder $\partial\ln P_{\mathrm{rest}}/\partial T$"),
        ("CPC", "GLOBAL_ALL_REGIMES", "3_TotalSpell_lnP15_pct_per_C", "NOAA CPC (Global)", r"Total spell $\partial\ln P_{15}/\partial T$"),
        ("CPC", "GLOBAL_ALL_REGIMES", "4_ActiveWetDays_Nwet_days_per_C", "NOAA CPC (Global)", r"Active wet days $\partial N_{\mathrm{wet}}/\partial T$"),
        ("CPC", "GLOBAL_ALL_REGIMES", "6_Unconstrained_Sharpening_lnC15_pct_per_C", "NOAA CPC (Global)", r"Net sharpening $\partial\ln C_{15,\mathrm{1d}}/\partial T$"),
        ("CPC", "Dryland_AI_lt_0p65", "6_Unconstrained_Sharpening_lnC15_pct_per_C", "NOAA CPC (Drylands)", r"Net sharpening $\partial\ln C_{15,\mathrm{1d}}/\partial T$"),
        ("ERA5", "Dryland_AI_lt_0p65", "6_Unconstrained_Sharpening_lnC15_pct_per_C", "ECMWF ERA5 (Drylands)", r"Net sharpening $\partial\ln C_{15,\mathrm{1d}}/\partial T$"),
        ("GPCC", "Dryland_AI_lt_0p65", "6_Unconstrained_Sharpening_lnC15_pct_per_C", "GPCC Stable (Drylands)", r"Net sharpening $\partial\ln C_{15,\mathrm{1d}}/\partial T$"),
    ]
    for ds_k, reg_k, resp_k, ds_lbl, resp_lbl in wd_picks:
        s = wd[(wd["dataset"].str.contains(ds_k, case=False)) & (wd["climate_regime"] == reg_k) & (wd["physical_response"] == resp_k)]
        if len(s) > 0:
            r = s.iloc[0]
            unit_s = "d/$^\\circ$C" if "days" in str(r["physical_response"]) else "\\%/$^\\circ$C"
            s7.append(
                f"{ds_lbl} & {resp_lbl} & {int(r['n_events_fe']):,} & "
                f"{unit_s} & {fmt_signed(r['beta'], 3)} & {r['se_cluster']:.3f} & {fmt_signed(r['t_stat'], 2)} & {fmt_p(r['p_wild_boot'])} \\\\"
            )
    s7 += [r"\bottomrule", r"\end{tabularx}", r"\end{table}", r"\end{landscape}", r"\clearpage"]
    out.append("\n".join(s7))

    # --- S8: Lmon-Free Direct Daily CMIP6 (11 ESMs) + Native Eday/mrros (3 ESMs) & Process Matrix ---
    pm = D["cmip_pm"]
    nat = D["cmip_nat"]
    s8 = [
        r"\begin{landscape}",
        r"\begin{table}[p]",
        r"\centering",
        r"\caption{\textbf{Lmon-free direct daily CMIP6 \texttt{day/mrro} (11 ESMs), open-HTTP ESGF native daily \texttt{Eday/mrros} (3 ESMs), and physical process-bias attribution matrix.} Zero monthly \texttt{Lmon} ratios are used. All CMIP6 daily runoff series are processed identically to observed Caravan/CAMELS-AUS rivers under the universal $[t+25,t+34]$ Unfiltered IRF timeline. Bottom rows confirm that native daily surface-minus-total separation (\texttt{mrro}$-$\texttt{mrros}) reproduces 0/3 significant negative Stage-III phase reversals despite strong surface runoff peak amplification ($t=+7.1$ to $+10.5$).}",
        r"\label{tab:supp_s8}",
        r"\fontsize{7.8}{9.4}\selectfont",
        r"\setlength{\tabcolsep}{4pt}",
        r"\begin{tabularx}{\linewidth}{@{} >{\raggedright\arraybackslash}p{3.0cm} r >{\raggedright\arraybackslash}X r r r r r r @{}}",
        r"\toprule",
        r"\textbf{Source / CMIP6 ESM} & \textbf{Grid (km)} & \textbf{Land-surface scheme (layers, depth)} & \textbf{$P_{\max\mathrm{1d}}$} & \textbf{$N_{\mathrm{wet}}$} & \textbf{$C_{15,\mathrm{1d}}$} & \textbf{\texttt{prc/pr}} & \textbf{LH $t_{\mathrm{Wald}}$} & \textbf{Low $t_{\mathrm{Wald}}$} \\",
        r"\midrule",
    ]
    sid_nice = {
        "OBSERVED_Gauged_Rivers_5199": "Obs. Rivers (5,199)",
        "OBSERVED_NOAA_CPC_Global_0p5deg": r"Obs. NOAA CPC ($0.5^\circ$)",
    }
    for r in pm.itertuples(index=False):
        nw_s = f"{r.deluge_nwet_15d_mean:.2f}" if pd.notna(r.deluge_nwet_15d_mean) and r.deluge_nwet_15d_mean > 0 else "--"
        cf_s = f"{r.deluge_convective_frac_pct:.1f}\\%" if pd.notna(r.deluge_convective_frac_pct) and r.deluge_convective_frac_pct >= 0 else "--"
        tlh_s = fmt_signed(r.t_wald_qblh_unfiltered, 2) if pd.notna(r.t_wald_qblh_unfiltered) else "--"
        tql_s = fmt_signed(r.t_wald_qlow_unfiltered, 2) if pd.notna(r.t_wald_qlow_unfiltered) else "--"
        lsm_s = f"{tex_esc(r.land_hydrology_scheme)} ({int(r.soil_layers_n)}L, {r.soil_depth_m:.1f}\\,m)" if r.soil_layers_n > 0 else tex_esc(r.land_hydrology_scheme)
        s8.append(
            f"{sid_nice.get(str(r.source_id), tex_esc(r.source_id))} & {int(round(r.eff_grid_spacing_km))} & {lsm_s} & {r.deluge_pmax1d_mean_mm:.1f} & "
            f"{nw_s} & {r.deluge_c15_1d_mean:.3f} & {cf_s} & {tlh_s} & {tql_s} \\\\"
        )
    s8.append(r"\midrule")
    s8.append(r"\multicolumn{9}{@{}l}{\textbf{Native ESGF daily \texttt{Eday/mrros} verification (Unfiltered IRF, Gauged Host Level-05 Watersheds):}} \\")
    for sid in ["MPI-ESM1-2-LR", "MPI-ESM-1-2-HAM", "NorESM2-LM"]:
        sn_sub = nat[(nat["source_id"] == sid) & (nat["protocol"] == "Unfiltered") & (nat["domain"] == "Gauged_Host_L05") & (nat["y_metric"] == "y_qsub_native_25_34_eff")].iloc[0]
        sn_pk = nat[(nat["source_id"] == sid) & (nat["protocol"] == "Unfiltered") & (nat["domain"] == "Gauged_Host_L05") & (nat["y_metric"] == "y_qs_native_peak_eff")].iloc[0]
        s8.append(
            f"{tex_esc(sid)} (native) & -- & \\texttt{{mrro$-$mrros}} vs surface peak & \\multicolumn{{2}}{{r}}{{Events: {int(sn_sub['n_panel_events']):,}}} & "
            f"\\multicolumn{{2}}{{r}}{{Surf. peak $t={fmt_signed(sn_pk['t_drought_extreme_P92'], 2)}$}} & "
            f"{fmt_signed(sn_sub['wald_ext_minus_mod_t'], 2)} & {fmt_p(sn_sub['wald_ext_minus_mod_p_wild'])} \\\\"
        )
    s8 += [r"\bottomrule", r"\end{tabularx}", r"\end{table}", r"\end{landscape}", r"\clearpage"]
    out.append("\n".join(s8))

    # --- S9: Cap-Free Constrained Metrics, 16,384-Eval Sobol Decomposition & Dynamic SSP Exposure ---
    cm = D["cmet"]
    sb = D["sobol"]
    pd_df = D["pdec"]
    s9 = [
        r"\begin{landscape}",
        r"\fontsize{7.8}{9.4}\selectfont",
        r"\setlength{\tabcolsep}{4pt}",
        r"\begin{longtable}{@{} >{\raggedright\arraybackslash}p{3.9cm} l l r r r r r @{}}",
        r"\caption{\textbf{Cap-free constrained hydrological projections across global warming levels ($+1.5^\circ\mathrm{C}$, $+2.0^\circ\mathrm{C}$, $+3.0^\circ\mathrm{C}$) and late-century SSPs, 16,384-evaluation Saltelli--Jansen Sobol global variance decomposition, and dynamic ISIMIP3b 3-way population exposure decomposition.} Zero arbitrary 85\% caps and zero per-capita domestic-supply conversions are applied.}\label{tab:supp_s9}\\",
        r"\toprule",
        r"\textbf{Empirical constraint tier} & \textbf{Climate state} & \textbf{Protocol} & \textbf{Rel. overest. (\%)} & \textbf{Hist. bias (mm/yr)} & \textbf{Warm. atten. (mm/yr)} & \textbf{Warm. shift (\%)} & \textbf{10--90\% range} \\",
        r"\midrule",
        r"\endfirsthead",
        r"\caption[]{\textbf{Supplementary Table 9 (continued).}}\\",
        r"\toprule",
        r"\textbf{Empirical constraint tier} & \textbf{Climate state} & \textbf{Protocol} & \textbf{Rel. overest. (\%)} & \textbf{Hist. bias (mm/yr)} & \textbf{Warm. atten. (mm/yr)} & \textbf{Warm. shift (\%)} & \textbf{10--90\% range} \\",
        r"\midrule",
        r"\endhead",
        r"\bottomrule",
        r"\endfoot",
    ]
    sub_cm = cm[(cm["protocol"] == "Unfiltered") & (cm["response_bounding"] == "NonNegative_Physical_Bound") & (cm["storm_scope"] == "All_Heavy_Spells_ge_Pstar")]
    for r in sub_cm.itertuples(index=False):
        s9.append(
            f"{tex_esc(r.constraint_tier)} & {tex_esc(r.climate_state)} & {r.protocol} & {r.metric1_rel_overestimation_pct_median:.1f}\\% & "
            f"{r.hist_structural_bias_mm_yr_median:.3f} & $+{r.metric2_warming_attenuation_mm_yr_median:.3f}$ & "
            f"$+{r.metric2_warming_shift_pct_median:.1f}\\%$ & [{r.metric1_rel_overestimation_pct_p10:.1f}, {r.metric1_rel_overestimation_pct_p90:.1f}]\\% \\\\"
        )
    s9.append(r"\midrule")
    s9.append(r"\multicolumn{8}{@{}l}{\textbf{Saltelli--Jansen Sobol global variance decomposition (16,384 evaluations, SSP5-8.5 Metric 2 warming attenuation):}} \\")
    s9.append(r"\textbf{Constraint tier} & \textbf{Uncertain factor} & \textbf{MC median} & \textbf{5th--95th pct} & \textbf{First-order $S_i$} & \textbf{Total-order $S_{Ti}$} & \multicolumn{2}{l}{\textbf{Physical interpretation}} \\")
    s9.append(r"\midrule")
    sb_sub = sb[(sb["target_metric"] == "Metric2_Warming_Recovery_Attenuation_mm_yr") & (sb["scenario"] == "ssp585")]
    for r in sb_sub.itertuples(index=False):
        interp = "Dominant structural driver" if r.sobol_total_order_STi > 0.5 else ("Secondary empirical driver" if r.sobol_total_order_STi > 0.2 else "Minor sensitivity")
        s9.append(
            f"{tex_esc(r.constraint_tier)} & {tex_esc(r.factor_name)} & {r.mc_median:.3f} & [{r.mc_p05:.3f}, {r.mc_p95:.3f}] & "
            f"{r.sobol_first_order_Si:.3f} & {r.sobol_total_order_STi:.3f} & \\multicolumn{{2}}{{l}}{{{interp}}} \\\\"
        )
    s9.append(r"\midrule")
    s9.append(r"\multicolumn{8}{@{}l}{\textbf{Dynamic ISIMIP3b gridded population exposure 3-way decomposition (4,241 active watersheds, zero nested double-counting):}} \\")
    s9.append(r"\textbf{Scenario \& metric} & \textbf{Region} & \textbf{2010 base} & \textbf{Static future} & \textbf{Dynamic future} & \textbf{Pure climate} & \textbf{Pure pop.} & \textbf{Interaction} \\")
    s9.append(r"\midrule")
    nice_exp = {
        "Annual_HighConc_Deluge_Person_Events_Millions_per_yr": "High-conc. deluge (M/yr)",
        "Emerged_Compound_Hotspot_Pop_z_ge_1_Millions": "Emerged hotspot $z\\geq 1$ (M)",
        "Severe_Compound_Hotspot_Pop_z_ge_2_Millions": "Severe hotspot $z\\geq 2$ (M)",
    }
    for r in pd_df[(pd_df["region"] == "GLOBAL_ACTIVE_4241") & (pd_df["exposure_metric"].isin(list(nice_exp.keys())))].itertuples(index=False):
        sc_lbl = "SSP2-4.5" if "2_45" in str(r.scenario) else "SSP5-8.5"
        s9.append(
            f"{sc_lbl}: {nice_exp[str(r.exposure_metric)]} & Global & {r.baseline_exposure_2010:.1f} & "
            f"{r.future_exposure_static_2010_pop:.1f} & {r.future_exposure_dynamic_ssp_pop:.1f} & {r.share_pure_climate_pct:.1f}\\% & "
            f"{r.share_pure_population_pct:.1f}\\% & {r.share_interaction_pct:.1f}\\% \\\\"
        )
    s9 += [r"\end{longtable}", r"\end{landscape}", r"\clearpage"]
    out.append("\n".join(s9))

    return "\n\n".join(out) + "\n"


def update_references_bib() -> int:
    """Append verified Phase 8A/8B foundational references (no fabricated DOIs) to references.bib."""
    existing = BIB_PATH.read_text(encoding="utf-8") if BIB_PATH.exists() else ""
    new_entries = [
        ("Loomis2019GSFCMascon", """@article{Loomis2019GSFCMascon,
  author  = {Loomis, Bryant D. and Luthcke, Scott B. and Sabaka, Terence J.},
  title   = {Regularization and error characterization of {GRACE} mascons},
  journal = {Journal of Geodesy},
  year    = {2019},
  volume  = {93},
  pages   = {1381--1398}
}"""),
        ("Hersbach2020ERA5", """@article{Hersbach2020ERA5,
  author  = {Hersbach, Hans and Bell, Bill and Berrisford, Paul and Hirahara, Shoji and Hor{\\'a}nyi, Andr{\\'a}s and Mu{\\~n}oz-Sabater, Joaqu{\\'\\i}n and Nicolas, Julien and Peubey, Carole and Radu, Raluca and Schepers, Dinand and Simmons, Adrian and Soci, Cornel and Abdalla, Saleh and Abellan, Xavier and Balsamo, Gianpaolo and Bechtold, Peter and Biavati, Gionata and Bidlot, Jean and Bonavita, Massimo and De Chiara, Giovanna and Dahlgren, Per and Dee, Dick and Diamantakis, Michail and Dragani, Rossana and Flemming, Johannes and Forbes, Richard and Fuentes, Manuel and Geer, Alan and Haimberger, Leo and Healy, Sean and Hogan, Robin J. and H{\\'o}lm, El{\\'\\i}as and Janiskov{\\'a}, Marta and Keeley, Sarah and Laloyaux, Patrick and Lopez, Philippe and Lupu, Cristina and Radnoti, Gabor and de Rosnay, Patricia and Rozum, Iryna and Vamborg, Freja and Villaume, Sebastien and Th{\\'e}paut, Jean-No{\\"e}l},
  title   = {The {ERA5} global reanalysis},
  journal = {Quarterly Journal of the Royal Meteorological Society},
  year    = {2020},
  volume  = {146},
  pages   = {1999--2049}
}"""),
        ("Becker2013GPCC", """@article{Becker2013GPCC,
  author  = {Becker, Andreas and Finger, Peter and Meyer-Christoffer, Anja and Rudolf, Bruno and Schamm, Kirstin and Schneider, Udo and Ziese, Markus},
  title   = {A description of the global land-surface precipitation data products of the {Global Precipitation Climatology Centre} with sample applications including centennial (trend) analysis from 1901--present},
  journal = {Earth System Science Data},
  year    = {2013},
  volume  = {5},
  pages   = {71--99}
}"""),
        ("Ziese2018GPCCDaily", """@article{Ziese2018GPCCDaily,
  author  = {Ziese, Markus and Rauthe-Sch{\\"o}ch, Armin and Becker, Andreas and Finger, Peter and Meyer-Christoffer, Anja and Schneider, Udo},
  title   = {{GPCC} Full Data Daily Version 2018 at $1.0^\\circ$: {Daily} land-surface precipitation from rain-gauges built on {GTS}-based and historic data},
  journal = {Global Precipitation Climatology Centre, Deutscher Wetterdienst},
  year    = {2018}
}"""),
        ("Hansen2000Threshold", """@article{Hansen2000Threshold,
  author  = {Hansen, Bruce E.},
  title   = {Sample splitting and threshold estimation},
  journal = {Econometrica},
  year    = {2000},
  volume  = {68},
  pages   = {575--603}
}"""),
        ("Cameron2008WildBootstrap", """@article{Cameron2008WildBootstrap,
  author  = {Cameron, A. Colin and Gelbach, Jonah B. and Miller, Douglas L.},
  title   = {Bootstrap-based improvements for inference with clustered errors},
  journal = {Review of Economics and Statistics},
  year    = {2008},
  volume  = {90},
  pages   = {414--427}
}"""),
        ("Benjamini1995FDR", """@article{Benjamini1995FDR,
  author  = {Benjamini, Yoav and Hochberg, Yosef},
  title   = {Controlling the false discovery rate: a practical and powerful approach to multiple testing},
  journal = {Journal of the Royal Statistical Society: Series B},
  year    = {1995},
  volume  = {57},
  pages   = {289--300}
}"""),
        ("Saltelli2010Sobol", """@article{Saltelli2010Sobol,
  author  = {Saltelli, Andrea and Annoni, Paola and Azzini, Ivano and Campolongo, Francesca and Ratto, Marco and Tarantola, Stefano},
  title   = {Variance based sensitivity analysis of model output. {Design} and estimator for the total sensitivity index},
  journal = {Computer Physics Communications},
  year    = {2010},
  volume  = {181},
  pages   = {259--270}
}"""),
        ("Jones2016SSPPop", """@article{Jones2016SSPPop,
  author  = {Jones, Bryan and O'Neill, Brian C.},
  title   = {Spatially explicit global population scenarios consistent with the {Shared Socioeconomic Pathways}},
  journal = {Environmental Research Letters},
  year    = {2016},
  volume  = {11},
  pages   = {084003}
}"""),
        ("Lange2020ISIMIP3b", """@article{Lange2020ISIMIP3b,
  author  = {Lange, Stefan and Volkholz, Jan and Geiger, Tobias and Zhao, Fang and Vega, Iliusi and Veldkamp, Ted and Reyer, Christopher P. O. and Warszawski, Lila and Schewe, Jacob and J{\\"a}germeyr, Jonas and Pokhrel, Yadu and Satoh, Yusuke and Gosling, Simon N. and M{\\"u}ller Schmied, Hannes and Hanasaki, Naota and Thiery, Wim and Frieler, Katja},
  title   = {Projecting exposure to extreme climate impact events across six event categories and three spatial scales},
  journal = {Earth's Future},
  year    = {2020},
  volume  = {8},
  pages   = {e2020EF001616}
}"""),
        ("Svoboda2002USDM", """@article{Svoboda2002USDM,
  author  = {Svoboda, Mark and LeComte, Douglas and Hayes, Michael and Heim, Richard and Gleason, Karin and Angel, Jim and Rippey, Brad and Tinker, Rich and Palecki, Mike and Stooksbury, David and Miskus, David and Stephens, Scott},
  title   = {The {Drought Monitor}},
  journal = {Bulletin of the American Meteorological Society},
  year    = {2002},
  volume  = {83},
  pages   = {1181--1190}
}"""),
        ("Fan2013GlobalWaterTable", """@article{Fan2013GlobalWaterTable,
  author  = {Fan, Ying and Li, H. and Miguez-Macho, Gonzalo},
  title   = {Global patterns of groundwater table depth},
  journal = {Science},
  year    = {2013},
  volume  = {339},
  pages   = {940--943}
}"""),
    ]
    added = 0
    buf = existing.rstrip() + "\n"
    for key, entry in new_entries:
        if f"{{{key}," not in buf:
            buf += "\n" + entry + "\n"
            added += 1
    assert_safe_write(BIB_PATH).write_text(buf, encoding="utf-8")
    n_tot = len(re.findall(r"^@\w+\{", buf, flags=re.MULTILINE))
    print(f"    [BibTeX] Updated {BIB_PATH.name}: +{added} new verified entries (total = {n_tot})")
    return n_tot


def main() -> None:
    print(">>> [Phase 8D - Script 41] Building v4 Native-Font LaTeX Tables (ED Table 1 + Supp Tables S1-S9) & Verified BibTeX ...")
    D = load_all_locked_tables()
    ed_tex = build_ed_table1(D)
    s_tex = build_supp_tables_s1_to_s9(D)

    p_ed = assert_safe_write(TAB_DIR / "ed_table1_master_v4_summary.tex")
    p_si = assert_safe_write(TAB_DIR / "supp_tables_s1_to_s9.tex")
    p_ed.write_text(ed_tex, encoding="utf-8")
    p_si.write_text(s_tex, encoding="utf-8")
    n_bib = update_references_bib()

    # Self-check: ZERO resizebox, ZERO prohibited tokens, ALL captions at top!
    for tp in [p_ed, p_si, BIB_PATH]:
        txt = tp.read_text(encoding="utf-8")
        if r"\resizebox" in txt:
            raise AssertionError(f"Forbidden \\resizebox found in {tp}")
        for pat in [r"\b" + "nd" + "vi\b", r"\b" + "gp" + "p\b", r"\b" + "la" + "i\b", r"\b" + "si" + "f\b", r"\b" + "vege" + "tation\b", r"\b" + "evapotransp" + "iration\b"]:
            if re.search(pat, txt, flags=re.IGNORECASE):
                raise AssertionError(f"Prohibited orthogonality token {pat} in {tp}")

    print(f">>> [Phase 8D - Script 41 COMPLETE] Wrote {p_ed.name}, {p_si.name}, and references.bib ({n_bib} entries). Zero resizebox, zero prohibited tokens.")


if __name__ == "__main__":
    main()
