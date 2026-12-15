# Concentrated drought-ending rainfall amplifies flood peaks and weakens subsurface water recovery

**Author:** Hongye Cao<sup>1,2,*</sup>  
<sup>1</sup>College of Geography and Environment, Xianyang Normal University, Xianyang, Shaanxi, China.  
<sup>2</sup>School of Geological Engineering and Geomatics, Chang'an University, Xi'an, Shaanxi, China.  
<sup>*</sup>Corresponding author: `caohy@chd.edu.cn`

---

## Overview & Archival DOIs (Release `v2.1.0`)

This repository contains the **active, end-to-end reproducible Python and LaTeX pipeline** accompanying the manuscript *"Concentrated drought-ending rainfall amplifies flood peaks and weakens subsurface water recovery"* (submitted to *Nature Climate Change*).

- **Code Repository (Zenodo Concept DOI):** [`10.5281/zenodo.25178940`](https://doi.org/10.5281/zenodo.25178940) (`whiplash_recharge_paradox_code_v2.1.0.zip`)
- **Derived Statistical Ledgers & Source Data (Zenodo Concept DOI):** [`10.5281/zenodo.25178992`](https://doi.org/10.5281/zenodo.25178992) (`whiplash_recharge_paradox_derived_ledgers_and_sourcedata_v2.1.0.zip`, including `Source_Data.xlsx` with 34 zero-NaN tabs and `master_manuscript_numbers_v5_lock.json`)
- **GitHub Mirror:** `https://github.com/HongyeCao/whiplash-recharge-paradox`

---

## Active Pipeline Architecture (`src/`)

| Stage | Script(s) | Scientific Scope |
| :--- | :--- | :--- |
| **1. Data Caching & Baseline** | `01a_*.py`, `02b_*.py`, `03_*.py`, `05_*.py`, `06_*.py`, `18_*.py`, `20_*.py` | Harmonizes 5,199 four-continent daily rivers (Caravan + CAMELS-AUS v2), 1,817 USGS daily boreholes, 241 ResOpsUS reservoirs, 64-specification multiverse audit, and operational USDM relief pairing. |
| **2. Universal Timeline & Multi-Tier Econometrics** | `29_phase8a_unified_timeline_and_unfiltered_irf.py`, `30_phase8a_borehole_extreme_tail_and_global_wells.py`, `31_phase8a_subdaily_intensity_validation.py`, `32_phase8a_multidataset_precip_and_climate_modes.py` | Enforces the universal non-overlapping timeline (`[t-7,t-1]`, `[t,t+14]`, `[t+15,t+24]`, `[t+25,t+34]`, `[t+35,t+45]`, `[t+46,t+60]`) under Quiet-buffer and Unfiltered IRF protocols with 2,000-replication Rademacher wild cluster bootstrap, Hansen–Davies supremum-Wald tests, three-continent boreholes (`n = 2,475`), dual-tier 1-h WMO/ERA5 validation, and ENSO+PDO+IOD-controlled 1979–2024 trends. |
| **3. Native ~300-km GRACE, Lmon-Free CMIP6 & Cap-Free Sobol** | `33_phase8b_grace_physical_footprint_3center_gwsa.py`, `34_phase8b_cmip6_true_daily_and_process_diagnosis.py`, `35_phase8b_sobol_uncertainty_and_dynamic_ssp_population.py`, `36_phase8b_audit_and_report.py`, `37_phase8c_lock_master_v4_ledger.py` | Evaluates 3-center GRACE/GRACE-FO (CSR, JPL, GSFC) TWSA and residual groundwater storage (`GWSA_res = TWSA - SMSA - SWEA - SWSA`) across 196 macro-basins (`>=100,000 km2`) and 1,454 non-overlapping `3°×3°` grid blocks; applies identical daily extraction directly to CMIP6 `day/mrro` (11 ESMs) and native ESGF `Eday/mrros` (3 ESMs); runs 16,384-evaluation Saltelli–Jansen Sobol decomposition and dynamic ISIMIP3b SSP2/SSP5 population exposure decomposition. |
| **4. Methodological & Accounting Closures (v5 Lock)** | `49_phase10_methodological_and_accounting_closures.py` | Formal GRACE `GWSA_res` error propagation (`P^2 / (sigma^2_TWSA + sigma^2_SMSA)` IVW & `196 -> 194 -> 192` funnel), unclamped `mrro - mrros` vs `max(0, mrro - mrros)` audit, WMO 1-h distance decay (`<=10..<=35 km`), strict `>=68-day` zero-overlap declustering, strict `ire == 0%` USDM audit, ResOpsUS dam-vs-5° cluster sensitivity, and per-factor Sobol conditional swings (`Delta Y_i`). |
| **5. Figures, Tables, Vector-PDF Gatekeeper & Verification** | `41_*.py`, `44_*.py`, `45_*.py`, `46_*.py`, `47_*.py`, `48_*.py`, `50_*.py`, `51_*.py`, `52_*.py`, `53_*.py` | Generates all 6 Main Figures, 9 Extended Data Figures, 16 Supplementary Figures (with 31/31 vector-PDF `pdftoppm` 10-pixel pure-white border verification), `Source_Data.xlsx`, publication-clean LaTeX tables, clean public bundles, standalone Overleaf archive, and full verification. |

---

## License

Released under the MIT License (`LICENSE`).
