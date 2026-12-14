# Hydroclimate Whiplash Flips Drought-Ending Deluges from Groundwater Recovery to Flash Floods

**Author**: Hongye Cao<sup>1,2,*</sup>  
1. College of Geography and Environment, Xianyang Normal University, Xianyang, Shaanxi, China.  
2. School of Geological Engineering and Geomatics, Chang'an University, Xi'an, Shaanxi, China.  
*Corresponding author(s): `caohy@chd.edu.cn`

- **Code Release Archive**: `https://doi.org/10.5281/zenodo.25178941` (`whiplash_recharge_paradox_code_v1.0.0.zip`)
- **Derived Ledgers & Source Data Archive**: `https://doi.org/10.5281/zenodo.25178993` (`whiplash_recharge_paradox_derived_ledgers_and_sourcedata_v1.0.0.zip`)
- **GitHub Repository**: `https://github.com/HongyeCao/whiplash-recharge-paradox`

---

## 1. Scientific Scope & Architecture

This archive provides the complete analytical, econometric, spatial block-bootstrap, six-continent projection, triple-constraint CMIP6 Global Warming Level (GWL) scaling, visualization, and LaTeX manuscript generation codebase (`src/01_*.py` through `src/28_*.py`), together with `Source_Data.xlsx` (16 worksheets, 0 missing values) and all locked derived statistical ledgers supporting the manuscript:

> Cao, H. *Hydroclimate whiplash flips drought-ending deluges from groundwater recovery to flash floods*.

All mechanisms and analyses are strictly physical, hydrogeological, soil-hydraulic (infiltration-excess overland quickflow versus vadose-zone matrix percolation and karst/macropore bypass), gravimetric (CSR RL06.3 and JPL RL06.3 CRI GRACE/GRACE-FO mascons), and reservoir-engineering-based (flood-control rule curves across 241 daily-operated ResOpsUS dams).

---

## 2. Public Data Sources

Raw daily/monthly public archives ingested by the pipeline (not redistributed in these lightweight bundles):
1. **NOAA CPC Global Unified 0.5-deg Daily Gauge Precipitation & GHCN_CAMS 2-m Air Temperature** (1979–2024): `https://downloads.psl.noaa.gov/Datasets/`
2. **Caravan Global Daily Catchment Hydrology** (4,638 basins): `https://doi.org/10.5281/zenodo.14673536`
3. **CAMELS-AUS v2 Australian Daily Catchments** (561 gauges): `https://doi.org/10.5281/zenodo.14289037`
4. **USGS NWIS Continuous Daily Groundwater Boreholes** (parameter `72019`, 1,817 active wells): `https://waterdata.usgs.gov/nwis`
5. **ResOpsUS Daily Reservoir Operations** (241 dams): `https://doi.org/10.5281/zenodo.5893641`
6. **US Drought Monitor (USDM) Operational County Records** (2000–2024): `https://droughtmonitor.unl.edu`
7. **HydroSHEDS / BasinATLAS v10 Watershed Polygons & Physical Hydrogeological Attributes** (4,241 active global Level-05 watersheds): `https://www.hydrosheds.org/hydroatlas`
8. **CSR RL06.3 & JPL RL06.3 CRI Monthly GRACE/GRACE-FO Mascons** (2002–2024): `https://www2.csr.utexas.edu/grace` and `https://grace.jpl.nasa.gov`
9. **Pangeo-CMIP6 Daily Precipitation & Runoff Zarr Stores** (10 quality-controlled ESMs across `historical`, `ssp245`, `ssp585`): `gs://cmip6`

---

## 3. Pipeline Reproduction Sequence (`conda` env: `Python 3.11`)

Required Python packages: `numpy`, `pandas`, `scipy`, `pyarrow`, `xarray`, `netCDF4`, `zarr`, `fsspec`, `gcsfs`, `geopandas`, `shapely`, `cartopy`, `matplotlib`, `openpyxl`, `pillow`, `pymupdf`.

- **Phase 1 (`src/01_*.py` – `src/02b_*.py`)**: Peak-anchored non-overlapping 15-day wet-spell extraction, unclamped subsurface recovery metrics, and within-(station x season) fixed-effects regressions.
- **Phase 2 (`src/03_*.py` – `src/06_*.py`)**: Continuous natural cubic spline $P^*$ crossover thresholds (1,000x 5-deg spatial block-bootstrap), hydrogeological moderators, GRACE closure, historical trends, and 64-specification multiverse audit.
- **Phase 3 (`src/07_*.py` – `src/09_*.py`)**: CMIP6 daily Zarr quality-control audit, meteorological smearing and land-surface phase-flip bias diagnosis, and constrained projections.
- **Phase 4–5 (`src/10_*.py` – `src/17_*.py`)**: Initial master statistical ledger and manuscript draft pipeline.
- **Phase 6A (`src/18_*.py` – `src/21_*.py`)**: Six-continent daily CPC Level-05 projection (1979–2024), CAMELS-AUS v2 expansion (5,199 global rivers), wall-to-wall 4,235-basin GRACE closure, operational false-drought-termination & USDM mirage discovery, and $+1.5/+2.0/+3.0\,^\circ\mathrm{C}$ GWL Time-of-Emergence & all-deluge water debt.
- **Phase 6B–6C (`src/22_*.py` – `src/27_*.py`)**: Six-figure spacious Morandi cartographic suite, spatially heterogeneous BasinATLAS specific yield $S_{y,b}$ + triple global constraints, warming-marginal surge decomposition, irrigation-deconfounded USDM two-way FE validation, exact logarithmic attribution identity, and native 8–9 pt landscape LaTeX tables.
- **Phase 7 (`src/28_phase7_final_polish_and_zenodo_release.py`)**: Final typesetting polish, DOI injection (`--data-doi`, `--code-doi`), Zenodo archival bundle generation, and 5-pass forensic verification.
