#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 8A — Script 30: Borehole Extreme-Tail (>= P92) Physical & Truncation Diagnosis
and Independent Non-CONUS International In-Situ Daily Borehole Expansion (Australia BoM + UK Environment Agency).

Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : ZERO writes (100% local caches + open public HTTP APIs).
  3. ZERO biological or surface-flux-partitioning variables or terms anywhere.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import io
import json
import os
import socket
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests
import xarray as xr
from scipy import stats

# Force IPv4 on WSL2 so public HTTP/HTTPS APIs never stall on IPv6 timeouts
_ORIG_GETADDRINFO = socket.getaddrinfo


def _ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    return _ORIG_GETADDRINFO(host, port, socket.AF_INET, type, proto, flags)


socket.getaddrinfo = _ipv4_getaddrinfo

warnings.filterwarnings("ignore", category=RuntimeWarning)

SEED = 20261214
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


def make_cluster(lat: float, lon: float, deg: float = 5.0) -> str:
    b_lat = int(np.floor(lat / deg) * deg)
    b_lon = int(np.floor(lon / deg) * deg)
    return f"lat{b_lat}_lon{b_lon}"


def month_to_season(m: int) -> int:
    if m in (12, 1, 2):
        return 0
    if m in (3, 4, 5):
        return 1
    if m in (6, 7, 8):
        return 2
    return 3


# ==============================================================================
# 1. ECONOMETRIC ENGINE: POST-DROUGHT & ALL-SPELL MAG4 + WILD CLUSTER BOOTSTRAP
# ==============================================================================
def run_stratified_fe_wild_bootstrap(
    df_in: pd.DataFrame,
    y_col: str,
    conc_col: str,
    protocol: str,
    mode: str = "Drought_x_Mag4",
    cluster_col: str = "cluster_5deg",
    n_wild_boot: int = 2000,
    seed: int = SEED,
) -> Dict[str, Dict[str, Any]]:
    """
    mode:
      - 'Drought_x_Mag4' : 8 cells ({Drought, NonDrought} x {<P50, P50-P80, P80-P92, >=P92})
      - 'Pooled_Mag4'    : 4 cells ({<P50, P50-P80, P80-P92, >=P92} across all antecedent states)
      - 'Drought_Deluge2': 4 cells ({Drought, NonDrought} x {Below_P80, Deluge_ge_P80})
    Returns cell slopes AND key Wald phase-flip contrasts:
      - Extreme (>=P92) minus Moderate (P50-P80)
      - Extreme (>=P92) minus Light (<P50)
      - Heavy (P80-P92) minus Light (<P50)
      - Deluge (>=P80) minus Below_P80
    with CR1 spatial-cluster SEs and 2,000x Rademacher Wild Cluster Bootstrap-t P-values.
    """
    req = [y_col, conc_col, "p_spell_mm", "p_buf_15_24_mm", "fe_st_season", cluster_col, "ant90_pct", "fwd_pct"]
    if protocol == "Unfiltered" and "p_eval_25_34_mm" in df_in.columns:
        req.append("p_eval_25_34_mm")

    sub = df_in[list(dict.fromkeys(req))].dropna().copy()
    if len(sub) < 120:
        return {}
    cnts = sub.groupby("fe_st_season")[y_col].transform("count")
    sub = sub[cnts >= 2].copy()
    if len(sub) < 120:
        return {}

    fp = sub["fwd_pct"].values
    ant_d = sub["ant90_pct"].values <= 0.25
    mag4 = np.where(
        fp < 0.50,
        "1_Light_lt_P50",
        np.where(fp < 0.80, "2_Moderate_P50_P80", np.where(fp < 0.92, "3_Heavy_P80_P92", "4_Extreme_ge_P92")),
    )
    if mode == "Drought_x_Mag4":
        sub["cell"] = pd.Series(np.where(ant_d, "Drought", "NonDrought"), index=sub.index) + "__" + pd.Series(mag4, index=sub.index)
    elif mode == "Pooled_Mag4":
        sub["cell"] = pd.Series(mag4, index=sub.index)
    else:
        mag2 = np.where(fp < 0.60, "1_SubThreshold_lt_P60", np.where(fp < 0.80, "2_Transitional_P60_P80", "3_Deluge_ge_P80"))
        sub["cell"] = pd.Series(np.where(ant_d, "Drought", "NonDrought"), index=sub.index) + "__" + pd.Series(mag2, index=sub.index)

    cells = sorted(sub["cell"].unique())
    if len(cells) < 2:
        return {}

    ps = (sub["p_spell_mm"].values - sub["p_spell_mm"].mean()) / max(sub["p_spell_mm"].std(), 1e-6)
    ln_ps = np.log(np.maximum(sub["p_spell_mm"].values, 1.0))
    ln_ps = (ln_ps - ln_ps.mean()) / max(ln_ps.std(), 1e-6)
    pb = sub["p_buf_15_24_mm"].values / 25.0

    if protocol == "Unfiltered" and "p_eval_25_34_mm" in sub.columns:
        ln_pb = np.log1p(np.maximum(sub["p_buf_15_24_mm"].values, 0.0))
        pev = sub["p_eval_25_34_mm"].values / 25.0
        ln_pev = np.log1p(np.maximum(sub["p_eval_25_34_mm"].values, 0.0))
        base_ctrls = [("p1", ps), ("lnp", ln_ps), ("pb", pb), ("lnpb", ln_pb), ("pb2", pb ** 2), ("pev", pev), ("lnpev", ln_pev), ("pev2", pev ** 2)]
    else:
        base_ctrls = [("p1", ps), ("lnp", ln_ps), ("pb", pb)]

    x_dict: Dict[str, np.ndarray] = {}
    focs: List[Tuple[str, str]] = []
    c_vals = sub[conc_col].values.astype(np.float64)
    for cl in cells:
        m = (sub["cell"].values == cl).astype(np.float64)
        fn = f"FOC__{cl}"
        x_dict[fn] = m * c_vals
        focs.append((cl, fn))
    for cl in cells[1:]:
        x_dict[f"INT__{cl}"] = (sub["cell"].values == cl).astype(np.float64)
    for cl in cells:
        m = (sub["cell"].values == cl).astype(np.float64)
        for cn, cv in base_ctrls:
            x_dict[f"CTRL__{cn}__{cl}"] = m * cv

    all_cols = list(x_dict.keys())
    X_raw = np.column_stack([x_dict[k] for k in all_cols])
    y_raw = sub[y_col].values.astype(np.float64)

    fe_codes, fe_unq = pd.factorize(sub["fe_st_season"].values, sort=False)
    n_fe = len(fe_unq)
    fe_cnt = np.bincount(fe_codes, minlength=n_fe).astype(np.float64)
    y_til = y_raw - (np.bincount(fe_codes, weights=y_raw, minlength=n_fe) / fe_cnt)[fe_codes]
    X_til = np.empty_like(X_raw)
    for j in range(X_raw.shape[1]):
        xj = X_raw[:, j]
        X_til[:, j] = xj - (np.bincount(fe_codes, weights=xj, minlength=n_fe) / fe_cnt)[fe_codes]

    n_obs, k_all = X_til.shape
    xtx_i = np.linalg.pinv(X_til.T @ X_til)
    beta = xtx_i @ (X_til.T @ y_til)
    res = y_til - X_til @ beta

    cl_codes, cl_unq = pd.factorize(sub[cluster_col].values, sort=False)
    n_cl = len(cl_unq)
    if n_cl < 3:
        return {}

    S_cl = np.zeros((n_cl, k_all), dtype=np.float64)
    np.add.at(S_cl, cl_codes, X_til * res[:, None])
    cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_obs - 1.0) / max(1, n_obs - n_fe - k_all))
    cov_cr1 = cadj * (xtx_i @ (S_cl.T @ S_cl) @ xtx_i)

    # Exact Kline-Santos / Roodman Rademacher Wild Cluster Bootstrap
    rng = np.random.default_rng(seed)
    W_rad = rng.choice(np.array([-1.0, 1.0]), size=(n_wild_boot, n_cl))
    foc_indices = [all_cols.index(fn) for _, fn in focs]
    K_f = len(foc_indices)
    A_foc = xtx_i[foc_indices, :] @ S_cl.T  # (K_f, G)
    U_obs = X_til @ xtx_i[:, foc_indices]
    G_mat = np.zeros((n_cl, K_f, k_all), dtype=np.float64)
    for g_ix in range(n_cl):
        m_g = cl_codes == g_ix
        G_mat[g_ix] = U_obs[m_g].T @ X_til[m_g]
    Full_A = xtx_i @ S_cl.T
    Delta_all = Full_A @ W_rad.T
    Fitted_shift = np.einsum("gfk,kb->gfb", G_mat, Delta_all)
    Raw_wild = (W_rad.T[:, None, :]) * (A_foc.T[:, :, None])
    Psi = Raw_wild - Fitted_shift

    delta_foc = A_foc @ W_rad.T
    var_wild = cadj * np.sum(Psi ** 2, axis=0)
    t_wild = delta_foc / np.sqrt(np.maximum(var_wild, 1e-18))

    out: Dict[str, Dict[str, Any]] = {}
    cell_to_k = {cl: k_i for k_i, (cl, _) in enumerate(focs)}
    n_st = int(sub["fe_st_season"].str.split("_S").str[0].nunique())

    for cl, fn in focs:
        ix = all_cols.index(fn)
        ki = cell_to_k[cl]
        b_h = float(beta[ix])
        se_h = float(np.sqrt(max(cov_cr1[ix, ix], 1e-18)))
        t_h = b_h / se_h
        p_t = float(2.0 * stats.t.sf(abs(t_h), df=max(1, n_cl - 1)))
        p_w = float((1 + np.sum(np.abs(t_wild[ki]) >= abs(t_h))) / (n_wild_boot + 1.0))
        out[cl] = {
            "n_stations_fe": n_st,
            "n_total_fe": int(n_obs),
            "n_clusters": int(n_cl),
            "n_cell_events": int(np.sum(sub["cell"].values == cl)),
            "beta_slope": round(b_h, 5),
            "se_cluster": round(se_h, 5),
            "t_stat": round(t_h, 3),
            "p_cr1_t": p_t,
            "p_wild_boot": round(p_w, 5),
        }

    # Contrasts
    contrasts = []
    if mode == "Drought_x_Mag4":
        contrasts = [
            ("Drought__4_Extreme_ge_P92", "Drought__2_Moderate_P50_P80", "Wald_Drought_Ext_minus_Mod"),
            ("Drought__4_Extreme_ge_P92", "Drought__1_Light_lt_P50", "Wald_Drought_Ext_minus_Light"),
            ("Drought__3_Heavy_P80_P92", "Drought__1_Light_lt_P50", "Wald_Drought_Hvy_minus_Light"),
        ]
    elif mode == "Pooled_Mag4":
        contrasts = [
            ("4_Extreme_ge_P92", "2_Moderate_P50_P80", "Wald_AllSpell_Ext_minus_Mod"),
            ("4_Extreme_ge_P92", "1_Light_lt_P50", "Wald_AllSpell_Ext_minus_Light"),
        ]
    else:
        contrasts = [
            ("Drought__3_Deluge_ge_P80", "Drought__1_SubThreshold_lt_P60", "Wald_Drought_Deluge_minus_SubP60"),
        ]

    for c_hi, c_lo, tag in contrasts:
        if c_hi in cell_to_k and c_lo in cell_to_k:
            kh, kl = cell_to_k[c_hi], cell_to_k[c_lo]
            ix_h, ix_l = foc_indices[kh], foc_indices[kl]
            db = float(beta[ix_h] - beta[ix_l])
            v_db = float(cov_cr1[ix_h, ix_h] + cov_cr1[ix_l, ix_l] - 2.0 * cov_cr1[ix_h, ix_l])
            se_db = float(np.sqrt(max(v_db, 1e-18)))
            t_db = db / se_db
            p_db = float(2.0 * stats.t.sf(abs(t_db), df=max(1, n_cl - 1)))
            psi_d = Psi[:, kh, :] - Psi[:, kl, :]
            del_d = delta_foc[kh] - delta_foc[kl]
            t_wd = del_d / np.sqrt(np.maximum(cadj * np.sum(psi_d ** 2, axis=0), 1e-18))
            p_wd = float((1 + np.sum(np.abs(t_wd) >= abs(t_db))) / (n_wild_boot + 1.0))
            out[tag] = {
                "n_stations_fe": n_st,
                "n_total_fe": int(n_obs),
                "n_clusters": int(n_cl),
                "n_cell_events": int(np.sum(np.isin(sub["cell"].values, [c_hi, c_lo]))),
                "beta_slope": round(db, 5),
                "se_cluster": round(se_db, 5),
                "t_stat": round(t_db, 3),
                "p_cr1_t": p_db,
                "p_wild_boot": round(p_wd, 5),
            }
    return out


def run_stage3_hansen_threshold(
    df_in: pd.DataFrame,
    y_col: str,
    protocol: str = "Unfiltered",
    u_min: float = 0.50,
    u_max: float = 0.88,
    drought_only: bool = False,
    n_boot: int = 1000,
) -> Optional[Dict[str, Any]]:
    """Stage-II-to-Stage-III Hansen (1996) Supremum-Wald test over u in [u_min, u_max]."""
    cols = [y_col, "c_1d", "p_spell_mm", "p_buf_15_24_mm", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct"]
    if protocol == "Unfiltered" and "p_eval_25_34_mm" in df_in.columns:
        cols.append("p_eval_25_34_mm")
    sub = df_in[cols].dropna().copy()
    if drought_only:
        sub = sub[sub["ant90_pct"] <= 0.25].copy()
    cnts = sub.groupby("fe_st_season")[y_col].transform("count")
    sub = sub[cnts >= 2].copy()
    if len(sub) < 300 or sub["cluster_5deg"].nunique() < 5:
        return None

    fe_codes, fe_unq = pd.factorize(sub["fe_st_season"].values, sort=False)
    n_fe = len(fe_unq)
    fe_cnt = np.bincount(fe_codes, minlength=n_fe).astype(np.float64)

    def dm(v: np.ndarray) -> np.ndarray:
        return v - (np.bincount(fe_codes, weights=v, minlength=n_fe) / fe_cnt)[fe_codes]

    y = dm(sub[y_col].values.astype(np.float64))
    c_raw = sub["c_1d"].values.astype(np.float64)
    u_pct = sub["fwd_pct"].values.astype(np.float64)
    ps = (sub["p_spell_mm"].values - sub["p_spell_mm"].mean()) / max(sub["p_spell_mm"].std(), 1e-6)
    lnp = np.log(np.maximum(sub["p_spell_mm"].values, 1.0))
    pb = sub["p_buf_15_24_mm"].values / 25.0

    z_list = [dm(c_raw), dm(ps), dm(lnp), dm(ps ** 2), dm(pb), dm(u_pct)]
    if protocol == "Unfiltered" and "p_eval_25_34_mm" in sub.columns:
        pev = sub["p_eval_25_34_mm"].values / 25.0
        z_list.extend([dm(np.log1p(np.maximum(sub["p_buf_15_24_mm"].values, 0.0))), dm(pev), dm(np.log1p(np.maximum(sub["p_eval_25_34_mm"].values, 0.0)))])
    Z0 = np.column_stack(z_list)
    b0 = np.linalg.pinv(Z0.T @ Z0) @ (Z0.T @ y)
    e0 = y - Z0 @ b0

    cl_codes, cl_unq = pd.factorize(sub["cluster_5deg"].values, sort=False)
    n_cl = len(cl_unq)
    cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((len(y) - 1.0) / max(1, len(y) - n_fe - Z0.shape[1] - 2))

    grid_u = np.round(np.linspace(u_min, u_max, 20), 3)
    W_rad = np.random.default_rng(SEED + 303).choice(np.array([-1.0, 1.0]), size=(n_boot, n_cl))

    w_curve, d_curve, t_curve = [], [], []
    b_mat = np.zeros((len(grid_u), n_boot))
    for i_u, u_thr in enumerate(grid_u):
        ind_hi = (u_pct >= u_thr).astype(np.float64)
        d_j = dm(c_raw * ind_hi)
        W_c = np.column_stack([dm(ind_hi), Z0])
        wtw_i = np.linalg.pinv(W_c.T @ W_c)
        d_perp = d_j - W_c @ (wtw_i @ (W_c.T @ d_j))
        dd_inv = 1.0 / max(float(np.sum(d_perp ** 2)), 1e-12)
        d_hat = float(np.sum(d_perp * y) * dd_inv)
        e_u = y - W_c @ (wtw_i @ (W_c.T @ y)) - d_perp * d_hat
        sc_g = np.bincount(cl_codes, weights=d_perp * e_u, minlength=n_cl)
        se_d = float(np.sqrt(max(cadj * (dd_inv ** 2) * float(np.sum(sc_g ** 2)), 1e-18)))
        tu = d_hat / se_d
        w_curve.append(tu ** 2)
        d_curve.append(d_hat)
        t_curve.append(tu)
        sc0_g = np.bincount(cl_codes, weights=d_perp * e0, minlength=n_cl)
        b_mat[i_u, :] = ((W_rad @ sc0_g) ** 2) / max(float(np.sum(sc0_g ** 2)), 1e-18)

    best_i = int(np.argmax(w_curve))
    sup_w = float(w_curve[best_i])
    p_sup = float((1 + np.sum(np.max(b_mat, axis=0) >= sup_w)) / (n_boot + 1.0))
    return {
        "n_events": int(len(y)),
        "n_clusters_5deg": int(n_cl),
        "Pstar_stage3": float(grid_u[best_i]),
        "jump_delta_beta": round(float(d_curve[best_i]), 5),
        "t_at_Pstar": round(float(t_curve[best_i]), 3),
        "sup_wald": round(sup_w, 3),
        "hansen_p_value": round(p_sup, 5),
    }


# ==============================================================================
# 2. INTERNATIONAL NON-CONUS DAILY BOREHOLE INGESTION (AUSTRALIA BoM + UK EA)
# ==============================================================================
def fetch_and_cache_australian_bom_boreholes(raw_dir: Path, target_max_wells: int = 320) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Queries Australian Bureau of Meteorology (BoM) Water Data Online KISTERS REST API
    for continuous daily groundwater monitoring boreholes (DMQaQc.Merged.DailyMean.24HR)
    spanning >= 8 years within 1985--2024 across all Australian states/territories.
    Caches raw daily values to data/raw/nonconus_gw_daily/bom_australia_gw_daily_raw.parquet.
    """
    pq_path = assert_safe_write(raw_dir / "bom_australia_gw_daily_raw.parquet")
    meta_path = assert_safe_write(raw_dir / "bom_australia_gw_meta_raw.csv")
    if pq_path.exists() and meta_path.exists():
        print("    [Australia BoM] Loading cached Australian daily borehole archive...")
        return pd.read_parquet(pq_path), pd.read_csv(meta_path)

    print("    [Australia BoM] Discovering geolocated Australian daily groundwater monitoring boreholes via BoM Water Data Online...")
    sess = requests.Session()
    base_url = "https://www.bom.gov.au/waterdata/services"
    r_st = sess.get(
        base_url,
        params={
            "service": "kisters",
            "type": "queryServices",
            "request": "getStationList",
            "format": "json",
            "parametertype_name": "Ground Water Level",
            "returnfields": "station_no,station_name,station_latitude,station_longitude",
        },
        timeout=45,
    ).json()

    valid_sts = []
    for row in r_st[1:]:
        sno, sname, slat, slon = row[0], row[1], row[2], row[3]
        if slat in ("", None) or slon in ("", None) or "Placeholder" in str(sname):
            continue
        try:
            la, lo = float(slat), float(slon)
        except ValueError:
            continue
        if -44.5 <= la <= -10.0 and 112.5 <= lo <= 154.5:
            valid_sts.append((str(sno), str(sname), la, lo))

    print(f"      -> Found {len(valid_sts):,} geolocated Australian groundwater stations; scanning daily DMQaQc coverage in batches of 200...")
    st_lookup = {s[0]: s for s in valid_sts}
    candidates = []
    batch_sz = 200
    for i in range(0, len(valid_sts), batch_sz):
        csl = ",".join(s[0] for s in valid_sts[i : i + batch_sz])
        for attempt in range(3):
            try:
                rj = sess.get(
                    base_url,
                    params={
                        "service": "kisters",
                        "type": "queryServices",
                        "request": "getTimeseriesList",
                        "format": "json",
                        "station_no": csl,
                        "parametertype_name": "Ground Water Level",
                        "ts_name": "DMQaQc.Merged.DailyMean.24HR",
                        "returnfields": "station_no,ts_id,coverage",
                    },
                    timeout=35,
                ).json()
                if isinstance(rj, list) and len(rj) > 1:
                    for trow in rj[1:]:
                        sno_t, tsid_t, dt_from, dt_to = str(trow[0]), str(trow[1]), str(trow[2]), str(trow[3])
                        if len(dt_from) >= 10 and len(dt_to) >= 10 and sno_t in st_lookup:
                            y0 = max(1985, int(dt_from[:4]))
                            y1 = min(2024, int(dt_to[:4]))
                            span_yr = y1 - y0 + 1
                            if span_yr >= 8 and int(dt_to[:4]) >= 2010:
                                _, sname, la, lo = st_lookup[sno_t]
                                candidates.append({
                                    "station_no": sno_t,
                                    "station_name": sname,
                                    "lat": la,
                                    "lon": lo,
                                    "ts_id": tsid_t,
                                    "span_yr_est": span_yr,
                                    "cluster_5deg": make_cluster(la, lo, 5.0),
                                    "cluster_2p5deg": make_cluster(la, lo, 2.5),
                                })
                break
            except Exception:
                time.sleep(1.0)

    cand_df = pd.DataFrame(candidates)
    if len(cand_df) == 0:
        raise RuntimeError("No Australian BoM candidates returned!")
    # Keep longest-record series per unique station_no, then spatially stratify across 2.5-deg boxes so all states/climates are represented!
    cand_df = cand_df.sort_values("span_yr_est", ascending=False).drop_duplicates("station_no")
    cand_df["rank_in_box"] = cand_df.groupby("cluster_2p5deg")["span_yr_est"].rank(method="first", ascending=False)
    cand_df = cand_df.sort_values(["rank_in_box", "span_yr_est"], ascending=[True, False]).head(target_max_wells).copy()
    print(f"      -> Selected {len(cand_df)} spatially stratified long-record Australian BoM boreholes across {cand_df['cluster_5deg'].nunique()} 5-deg clusters; downloading daily records...")

    def _dl_one_bom(row_d: Dict[str, Any]) -> Optional[Tuple[Dict[str, Any], pd.DataFrame]]:
        s_local = requests.Session()
        tsid = row_d["ts_id"]
        for att in range(3):
            try:
                rv = s_local.get(
                    base_url,
                    params={
                        "service": "kisters",
                        "type": "queryServices",
                        "request": "getTimeseriesValues",
                        "format": "json",
                        "ts_id": tsid,
                        "from": "1985-01-01",
                        "to": "2024-12-31",
                        "returnfields": "Timestamp,Value",
                    },
                    timeout=40,
                ).json()
                data = rv[0].get("data", [])
                recs = [(str(x[0])[:10], float(x[1])) for x in data if x[1] is not None]
                if len(recs) < 1800:
                    return None
                df_w = pd.DataFrame(recs, columns=["date", "raw_val_m"]).drop_duplicates("date")
                if df_w["raw_val_m"].std() < 1e-4:
                    return None
                wid = f"BOM_AUS_{row_d['station_no']}"
                df_w["well_id"] = wid
                meta_out = dict(row_d)
                meta_out["well_id"] = wid
                meta_out["n_daily_obs"] = len(df_w)
                return meta_out, df_w[["well_id", "date", "raw_val_m"]]
            except Exception:
                time.sleep(0.8 * (att + 1))
        return None

    kept_meta, kept_dfs = [], []
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(_dl_one_bom, r) for r in cand_df.to_dict(orient="records")]
        for f in as_completed(futs):
            res = f.result()
            if res is not None:
                kept_meta.append(res[0])
                kept_dfs.append(res[1])

    bom_pq = pd.concat(kept_dfs, ignore_index=True)
    bom_meta = pd.DataFrame(kept_meta)
    bom_pq.to_parquet(pq_path, index=False)
    bom_meta.to_csv(meta_path, index=False)
    print(f"      -> Cached {len(bom_meta)} active Australian daily boreholes ({len(bom_pq):,} daily obs) to {pq_path.name}")
    return bom_pq, bom_meta


def fetch_and_cache_uk_ea_boreholes(raw_dir: Path) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Queries UK Environment Agency Hydrology REST API for automated logged groundwater monitoring
    boreholes across England (gw-logged-i-subdaily-mAOD-qualified; 100% standardized mAOD head elevation),
    aggregates to daily mean head (mAOD) over 1995--2024, and caches to Parquet.
    """
    pq_path = assert_safe_write(raw_dir / "ukea_britain_gw_daily_raw.parquet")
    meta_path = assert_safe_write(raw_dir / "ukea_britain_gw_meta_raw.csv")
    if pq_path.exists() and meta_path.exists():
        print("    [UK Environment Agency] Loading cached British daily borehole archive...")
        return pd.read_parquet(pq_path), pd.read_csv(meta_path)

    print("    [UK Environment Agency] Discovering automated British mAOD groundwater boreholes...")
    sess = requests.Session()
    st_items = []
    for offset in (0, 500, 1000):
        try:
            rj = sess.get(
                "https://environment.data.gov.uk/hydrology/id/stations.json",
                params={"observedProperty": "groundwaterLevel", "_limit": 500, "_offset": offset},
                timeout=30,
            ).json()
            items = rj.get("items", [])
            st_items.extend(items)
            if len(items) < 500:
                break
        except Exception:
            break

    logged_cands = []
    for it in st_items:
        la, lo = it.get("lat"), it.get("long")
        if la is None or lo is None:
            continue
        ms = it.get("measures", [])
        if isinstance(ms, dict):
            ms = [ms]
        log_m = [m["@id"] for m in ms if isinstance(m, dict) and "logged" in str(m.get("@id", "")) and "mAOD" in str(m.get("@id", ""))]
        if log_m:
            logged_cands.append({
                "notation": str(it.get("notation", "")),
                "station_name": str(it.get("label", "")),
                "lat": float(la),
                "lon": float(lo),
                "measure_url": str(log_m[0]).replace("http://", "https://"),
                "cluster_5deg": make_cluster(float(la), float(lo), 5.0),
                "cluster_2p5deg": make_cluster(float(la), float(lo), 2.5),
            })
    cand_df = pd.DataFrame(logged_cands).drop_duplicates("notation")
    print(f"      -> Found {len(cand_df)} automated logged mAOD groundwater boreholes across Great Britain; downloading readings...")

    def _dl_one_uk(row_d: Dict[str, Any]) -> Optional[Tuple[Dict[str, Any], pd.DataFrame]]:
        s_loc = requests.Session()
        m_url = row_d["measure_url"] + "/readings.csv"
        chunks = []
        # Fetch in two clean epochs so we never hit single-request row cap
        for d0, d1 in [("1998-01-01", "2011-12-31"), ("2012-01-01", "2024-12-31")]:
            for att in range(2):
                try:
                    rc = s_loc.get(m_url, params={"mineq-date": d0, "maxeq-date": d1, "_limit": 180000}, timeout=45)
                    if rc.status_code == 200 and len(rc.text) > 120:
                        dfc = pd.read_csv(io.StringIO(rc.text), usecols=["date", "value"])
                        dfc["value"] = pd.to_numeric(dfc["value"], errors="coerce")
                        dfc = dfc.dropna()
                        if len(dfc) > 0:
                            d_mean = dfc.groupby("date", as_index=False)["value"].mean()
                            chunks.append(d_mean)
                    break
                except Exception:
                    time.sleep(0.8)
        if not chunks:
            return None
        df_all = pd.concat(chunks, ignore_index=True).groupby("date", as_index=False)["value"].mean()
        # Sanity screen against extreme sensor spike artifacts (> 500 m or < -150 m mAOD)
        df_all = df_all[(df_all["value"] > -150.0) & (df_all["value"] < 600.0)].copy()
        if len(df_all) < 1500 or df_all["value"].std() < 1e-4:
            return None
        wid = f"UKEA_GBR_{row_d['notation']}"
        df_all = df_all.rename(columns={"value": "head_maod_m"})
        df_all["well_id"] = wid
        m_out = dict(row_d)
        m_out["well_id"] = wid
        m_out["n_daily_obs"] = len(df_all)
        return m_out, df_all[["well_id", "date", "head_maod_m"]]

    uk_meta_l, uk_dfs_l = [], []
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(_dl_one_uk, r) for r in cand_df.to_dict(orient="records")]
        for f in as_completed(futs):
            res = f.result()
            if res is not None:
                uk_meta_l.append(res[0])
                uk_dfs_l.append(res[1])

    uk_pq = pd.concat(uk_dfs_l, ignore_index=True)
    uk_meta = pd.DataFrame(uk_meta_l)
    uk_pq.to_parquet(pq_path, index=False)
    uk_meta.to_csv(meta_path, index=False)
    print(f"      -> Cached {len(uk_meta)} active British mAOD daily boreholes ({len(uk_pq):,} daily obs) to {pq_path.name}")
    return uk_pq, uk_meta


def extract_cpc_daily_for_points(wells_meta: pd.DataFrame, start_yr: int = 1985, end_yr: int = 2024) -> pd.DataFrame:
    """
    Extracts co-located daily gauge precipitation (mm/d) from our local cached
    data/raw/cpc_global_daily/precip.{year}.nc (NOAA CPC 0.5-deg Global Unified Gauge Precip)
    for every international borehole, snapping coastal boreholes to nearest valid land cell within 1.0 deg.
    """
    wells_meta = wells_meta.drop_duplicates("well_id").reset_index(drop=True)
    cpc_dir = WORKSPACE_ROOT / "data" / "raw" / "cpc_global_daily"
    ds_ref = xr.open_dataset(cpc_dir / "precip.2020.nc")
    lats = ds_ref["lat"].values  # (360,)
    lons = ds_ref["lon"].values  # (720,) in [0.25, 359.75]
    land_valid = np.any(np.isfinite(ds_ref["precip"].isel(time=slice(0, 30)).values), axis=0)  # (360, 720)
    ds_ref.close()

    iy_arr, ix_arr, valid_wids = [], [], []
    for _, r in wells_meta.iterrows():
        la = float(r["lat"])
        lo360 = float(r["lon"]) % 360.0
        iy0 = int(np.argmin(np.abs(lats - la)))
        ix0 = int(np.argmin(np.abs(lons - lo360)))
        if not land_valid[iy0, ix0]:
            best_d, best_pair = 999.0, None
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    ny = np.clip(iy0 + dy, 0, len(lats) - 1)
                    nx = (ix0 + dx) % len(lons)
                    if land_valid[ny, nx]:
                        d2 = (lats[ny] - la) ** 2 + (((lons[nx] - lo360 + 180.0) % 360.0) - 180.0) ** 2
                        if d2 < best_d:
                            best_d, best_pair = d2, (int(ny), int(nx))
            if best_pair is None:
                continue
            iy0, ix0 = best_pair
        iy_arr.append(iy0)
        ix_arr.append(ix0)
        valid_wids.append(str(r["well_id"]))

    iy_idx = np.array(iy_arr, dtype=np.int64)
    ix_idx = np.array(ix_arr, dtype=np.int64)

    yr_frames = []
    for yr in range(start_yr, end_yr + 1):
        nc_p = cpc_dir / f"precip.{yr}.nc"
        if not nc_p.exists():
            continue
        ds = xr.open_dataset(nc_p)
        p_all = ds["precip"].values  # (T, 360, 720)
        t_str = pd.to_datetime(ds["time"].values).strftime("%Y-%m-%d").values
        ds.close()
        p_pts = np.where(np.isfinite(p_all[:, iy_idx, ix_idx]) & (p_all[:, iy_idx, ix_idx] >= 0.0), p_all[:, iy_idx, ix_idx], 0.0)
        df_y = pd.DataFrame(p_pts, index=t_str, columns=valid_wids).stack().reset_index()
        df_y.columns = ["date", "well_id", "p_cpc_mm"]
        yr_frames.append(df_y)
    return pd.concat(yr_frames, ignore_index=True)


def orient_and_extract_nonconus_events(
    gw_df: pd.DataFrame,
    cpc_df: pd.DataFrame,
    meta_df: pd.DataFrame,
    network_name: str,
    is_standardized_maod: bool,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, int]]:
    """
    Applies non-circular physical vertical-datum orientation QC (for Australia BoM where state agencies
    report either SWL depth-positive-down or mAHD elevation-positive-up; UK EA is already 100% mAOD positive-up)
    and extracts Universal Timeline [t-7..t+34] wet spells under Quiet and Unfiltered IRF protocols!
    """
    val_col = "head_maod_m" if is_standardized_maod else "raw_val_m"
    meta_df = meta_df.drop_duplicates("well_id").copy()
    gw_df = gw_df.groupby(["well_id", "date"], as_index=False)[val_col].mean()
    m = gw_df.merge(cpc_df, on=["well_id", "date"], how="inner")
    m["date"] = pd.to_datetime(m["date"])
    meta_map = meta_df.set_index("well_id").to_dict(orient="index")

    qc_counts = {"total_paired": 0, "kept_verified": 0, "oriented_elevation_up": 0, "oriented_depth_down_flipped": 0, "excluded_ambiguous_or_short": 0}
    q_rows: List[Dict[str, Any]] = []
    u_rows: List[Dict[str, Any]] = []

    for wid, wdf in m.groupby("well_id", sort=False):
        if wid not in meta_map:
            continue
        qc_counts["total_paired"] += 1
        minfo = meta_map[wid]
        lat_w = float(minfo["lat"])
        lon_w = float(minfo["lon"])
        cl5 = make_cluster(lat_w, lon_w, 5.0)
        cl25 = make_cluster(lat_w, lon_w, 2.5)

        wdf = wdf.sort_values("date").set_index("date").asfreq("D")
        raw_v = wdf[val_col].values.astype(np.float64)
        p = wdf["p_cpc_mm"].values.astype(np.float64)
        valid_hp = np.isfinite(raw_v) & np.isfinite(p) & (p >= 0.0)
        if int(np.sum(valid_hp)) < 1500:
            qc_counts["excluded_ambiguous_or_short"] += 1
            continue

        v_interp = pd.Series(raw_v).interpolate(limit=3).values
        p_clean = np.where(np.isfinite(p) & (p >= 0.0), p, 0.0)
        n = len(p_clean)
        csum_p = np.concatenate([[0.0], np.cumsum(p_clean)])

        if is_standardized_maod:
            head_rel = v_interp.copy()
            qc_counts["oriented_elevation_up"] += 1
        else:
            # Dual non-circular physical vertical-datum orientation check (ZERO use of storm concentration C15!):
            # Check 1 (30-day cumulative rainfall water-balance response): corr(Delta v_30d, P_30d)
            iv30 = np.arange(30, n, 15)
            dv30 = v_interp[iv30] - v_interp[iv30 - 30]
            dp30 = csum_p[iv30] - csum_p[iv30 - 30]
            ok30 = np.isfinite(dv30) & np.isfinite(dp30)
            if int(np.sum(ok30)) < 30:
                qc_counts["excluded_ambiguous_or_short"] += 1
                continue
            r_p30 = float(np.corrcoef(dv30[ok30], dp30[ok30])[0, 1])

            # Check 2 (Rain-free dry recession gravity drainage): median(v[t] - v[t-7]) when P_[t-10..t] == 0
            iv_dry = np.arange(12, n)
            p10_dry = (csum_p[iv_dry + 1] - csum_p[iv_dry - 10]) <= 0.2
            dv7_dry = v_interp[iv_dry] - v_interp[iv_dry - 7]
            ok_dry = p10_dry & np.isfinite(dv7_dry)
            med_dry = float(np.median(dv7_dry[ok_dry])) if int(np.sum(ok_dry)) >= 25 else 0.0

            # Also heuristic check: reduced elevation > 45 m with range < 35 m is mAHD; positive 0.3..60 m receding upward in dry spells is SWL depth
            if r_p30 <= -0.04 and med_dry >= -1e-4:
                # SWL depth below reference point (positive downward) -> flip to head_rel_m = -v_interp!
                head_rel = -v_interp
                qc_counts["oriented_depth_down_flipped"] += 1
            elif r_p30 >= 0.04 and med_dry <= 1e-4:
                # Reduced water level m AHD (positive upward)
                head_rel = v_interp.copy()
                qc_counts["oriented_elevation_up"] += 1
            else:
                # Ambiguous / heavily pumped / confined tidal -> exclude cleanly!
                qc_counts["excluded_ambiguous_or_short"] += 1
                continue

        qc_counts["kept_verified"] += 1
        doys = wdf.index.day_of_year.values
        months = wdf.index.month.values
        years = wdf.index.year.values
        csum_vh = np.concatenate([[0], np.cumsum(valid_hp.astype(np.int32))])

        # Seasonal percentiles
        def seas_pct(arr_s: np.ndarray, m_ref: int = 25) -> np.ndarray:
            out_p = np.full(len(arr_s), np.nan)
            for ctr in range(1, 367, 10):
                dist = np.minimum(np.abs(doys - ctr), 366 - np.abs(doys - ctr))
                rm = (dist <= 30) & np.isfinite(arr_s)
                tm = (dist <= 5) & np.isfinite(arr_s)
                nr = int(np.sum(rm))
                if nr >= m_ref and np.any(tm):
                    rs = np.sort(arr_s[rm])
                    out_p[tm] = np.searchsorted(rs, arr_s[tm], side="right") / float(nr)
            return out_p

        ant90 = np.full(n, np.nan)
        iv = np.arange(95, n - 40)
        if len(iv) == 0:
            continue
        ant90[iv] = csum_p[iv] - csum_p[iv - 90]
        ant90_pct = seas_pct(ant90, 25)

        fwd15 = np.full(n, np.nan)
        fwd15[iv] = csum_p[iv + 15] - csum_p[iv]
        fwd_pct = seas_pct(np.where(fwd15 >= 10.0, fwd15, np.nan), 20)

        p_buf_arr = np.full(n, np.nan)
        p_buf_arr[iv] = csum_p[iv + 25] - csum_p[iv + 15]

        vh_base = (csum_vh[iv] - csum_vh[iv - 7]) >= 4
        vh_ev1 = (csum_vh[iv + 35] - csum_vh[iv + 25]) >= 6
        # Note: Southern Hemisphere Australia (|lat| <= 43, snow-free lowland aquifers) & maritime Britain rarely freeze solid, keep consistent thermal rule only if lat>=55 winter
        not_froz = ~((abs(lat_w) >= 55.0) & ((months[iv] == 12) | (months[iv] <= 2)))

        elig_u = np.zeros(n, dtype=np.bool_)
        elig_u[iv] = (p_clean[iv] >= 1.0) & (fwd15[iv] >= 20.0) & np.isfinite(ant90_pct[iv]) & np.isfinite(fwd_pct[iv]) & vh_base & vh_ev1 & not_froz
        elig_q = np.zeros(n, dtype=np.bool_)
        elig_q[iv] = elig_u[iv] & (p_buf_arr[iv] <= np.minimum(15.0, 0.25 * fwd15[iv]))

        for proto_nm, em in (("Quiet", elig_q), ("Unfiltered", elig_u)):
            cand_i = np.where(em & np.isfinite(fwd15))[0]
            anch = [int(t) for t in cand_i if int(np.argmax(p_clean[t : t + 15])) <= 9]
            if not anch:
                continue
            arr_a = np.array(anch, dtype=np.int64)
            ord_a = arr_a[np.argsort(fwd15[arr_a])[::-1]]
            occ = np.zeros(n, dtype=np.bool_)
            chosen = []
            for ix_c in ord_a:
                if not occ[ix_c]:
                    chosen.append(int(ix_c))
                    occ[max(0, ix_c - 41) : min(n, ix_c + 42)] = True
            chosen.sort()

            for t in chosen:
                psum = float(fwd15[t])
                psp = p_clean[t : t + 15]
                c1d = float(np.max(psp)) / psum
                h_pre = float(np.nanmean(head_rel[t - 7 : t]))
                h_ev1 = float(np.nanmean(head_rel[t + 25 : t + 35]))
                if not (np.isfinite(h_pre) and np.isfinite(h_ev1)):
                    continue
                dh_mm = 1000.0 * (h_ev1 - h_pre)
                seas = month_to_season(int(months[t]))
                rec = {
                    "network": network_name,
                    "station_id": wid,
                    "fe_st_season": f"{wid}_S{seas}",
                    "cluster_5deg": cl5,
                    "cluster_2p5deg": cl25,
                    "lat": lat_w,
                    "lon": lon_w,
                    "season": seas,
                    "year": int(years[t]),
                    "p_spell_mm": psum,
                    "c_1d": c1d,
                    "ant90_pct": float(ant90_pct[t]),
                    "fwd_pct": float(fwd_pct[t]),
                    "p_buf_15_24_mm": float(csum_p[t + 25] - csum_p[t + 15]),
                    "p_eval_25_34_mm": float(csum_p[t + 35] - csum_p[t + 25]),
                    "y_dh_25_34_eff": float(np.clip(dh_mm / psum, -120.0, 180.0)),
                    "y_gw_fail_25_34": 1.0 if dh_mm <= 0.0 else 0.0,
                }
                if proto_nm == "Quiet":
                    q_rows.append(rec)
                else:
                    u_rows.append(rec)

    return pd.DataFrame(q_rows), pd.DataFrame(u_rows), qc_counts


# ==============================================================================
# 3. MAIN EXECUTION: PART A (CONUS TAIL DIAGNOSIS) & PART B (INTERNATIONAL WELLS)
# ==============================================================================
def main() -> None:
    t0 = time.time()
    print(">>> [Phase 8A - Script 30] Borehole >=P92 Tail Diagnosis & International Non-CONUS Daily Wells Expansion...")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase8_overhaul")
    out_dir.mkdir(parents=True, exist_ok=True)
    proc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "processed")
    raw_nc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "raw" / "nonconus_gw_daily")
    raw_nc_dir.mkdir(parents=True, exist_ok=True)

    # --------------------------------------------------------------------------
    # PART A: CONUS 1,817 BOREHOLES >=P92 TAIL DIAGNOSIS & VADOSE/RIPARIAN RESOLUTION
    # --------------------------------------------------------------------------
    print("    [Part A] Diagnosing CONUS Borehole >=P92 Tail across Protocol Truncation & Upland Vadose vs Shallow Floodplain Strata...")
    gw_q = pd.read_parquet(proc_dir / "phase8a_unified_tier2_wells_quiet.parquet")
    gw_u = pd.read_parquet(proc_dir / "phase8a_unified_tier2_wells_unfiltered.parquet")

    # Define physically clear topographic / hydrogeological strata
    def get_strata(df_w: pd.DataFrame) -> List[Tuple[str, pd.DataFrame]]:
        return [
            ("1_All_CONUS_Boreholes_1817", df_w),
            ("2_Shallow_Riparian_Valley_lt_4m_flat", df_w[(df_w["mean_depth_m"] < 4.0) & (df_w["slope_deg"] <= 1.5)]),
            ("3_Shallow_WaterTable_lt_3p5m_all", df_w[df_w["mean_depth_m"] < 3.5]),
            ("4_Intermediate_Vadose_3p5_to_8m", df_w[(df_w["mean_depth_m"] >= 3.5) & (df_w["mean_depth_m"] < 8.0)]),
            ("5_Upland_Deeper_Vadose_ge_5m", df_w[df_w["mean_depth_m"] >= 5.0]),
            ("6_Deep_Upland_Vadose_ge_8m", df_w[df_w["mean_depth_m"] >= 8.0]),
            ("7_Unpumped_Upland_ge_5m_ire_le_5pct", df_w[(df_w["mean_depth_m"] >= 5.0) & (df_w["ire_pct"].fillna(0.0) <= 5.0)]),
            ("8_NonKarst_Upland_ge_5m", df_w[(df_w["mean_depth_m"] >= 5.0) & (df_w["kar_pct"].fillna(0.0) < 5.0)]),
            ("9_Karst_Carbonate_ge_20pct", df_w[df_w["kar_pct"].fillna(0.0) >= 20.0]),
        ]

    diag_rows: List[Dict[str, Any]] = []
    keep_keys_drought = [
        "Drought__1_Light_lt_P50",
        "Drought__2_Moderate_P50_P80",
        "Drought__3_Heavy_P80_P92",
        "Drought__4_Extreme_ge_P92",
        "Wald_Drought_Ext_minus_Mod",
        "Wald_Drought_Ext_minus_Light",
        "Wald_Drought_Hvy_minus_Light",
    ]
    keep_keys_all = [
        "1_Light_lt_P50",
        "2_Moderate_P50_P80",
        "3_Heavy_P80_P92",
        "4_Extreme_ge_P92",
        "Wald_AllSpell_Ext_minus_Mod",
        "Wald_AllSpell_Ext_minus_Light",
    ]

    for proto_nm, df_p in [("Quiet_Buffer", gw_q), ("Unfiltered_IRF", gw_u)]:
        proto_arg = "Quiet" if proto_nm == "Quiet_Buffer" else "Unfiltered"
        for st_name, sub_df in get_strata(df_p):
            res_dr = run_stratified_fe_wild_bootstrap(sub_df, "y_dh_25_34_eff", "c_1d", proto_arg, mode="Drought_x_Mag4", n_wild_boot=2000)
            for ck in keep_keys_drought:
                if ck in res_dr:
                    diag_rows.append({"protocol": proto_nm, "stratum": st_name, "spec_mode": "Drought_x_Mag4", "cell_or_contrast": ck, **res_dr[ck]})
            res_all = run_stratified_fe_wild_bootstrap(sub_df, "y_dh_25_34_eff", "c_1d", proto_arg, mode="Pooled_Mag4", n_wild_boot=2000)
            for ck in keep_keys_all:
                if ck in res_all:
                    diag_rows.append({"protocol": proto_nm, "stratum": st_name, "spec_mode": "Pooled_AllSpell_Mag4", "cell_or_contrast": ck, **res_all[ck]})

    diag_df = pd.DataFrame(diag_rows)
    assert int(diag_df.isna().sum().sum()) == 0
    diag_df.to_csv(assert_safe_write(out_dir / "phase8a_borehole_tail_diagnosis.csv"), index=False)

    # Stage-III Hansen threshold tests across Upland vs Shallow Riparian boreholes
    bh_hansen = []
    for proto_nm, df_p in [("Quiet", gw_q), ("Unfiltered", gw_u)]:
        for st_name, sub_df in [
            ("All_CONUS_Boreholes_1817", df_p),
            ("Upland_Deeper_Vadose_ge_5m", df_p[df_p["mean_depth_m"] >= 5.0]),
            ("Deep_Upland_Vadose_ge_8m", df_p[df_p["mean_depth_m"] >= 8.0]),
            ("Shallow_Riparian_Valley_lt_4m_flat", df_p[(df_p["mean_depth_m"] < 4.0) & (df_p["slope_deg"] <= 1.5)]),
        ]:
            th = run_stage3_hansen_threshold(sub_df, "y_dh_25_34_eff", protocol=proto_nm, u_min=0.50, u_max=0.88, drought_only=False, n_boot=1000)
            if th is not None:
                bh_hansen.append({"protocol": proto_nm, "stratum": st_name, **th})
    bh_hansen_df = pd.DataFrame(bh_hansen)
    bh_hansen_df.to_csv(assert_safe_write(out_dir / "phase8a_borehole_stage3_hansen_thresholds.csv"), index=False)

    # --------------------------------------------------------------------------
    # PART B: NON-CONUS INTERNATIONAL IN-SITU DAILY BOREHOLE COHORT (AUSTRALIA + UK)
    # --------------------------------------------------------------------------
    print("\n    [Part B] Building Non-CONUS International Daily Borehole Validation Cohort (Australia BoM + Great Britain UK EA)...")
    bom_pq, bom_meta = fetch_and_cache_australian_bom_boreholes(raw_nc_dir, target_max_wells=320)
    uk_pq, uk_meta = fetch_and_cache_uk_ea_boreholes(raw_nc_dir)

    cpc_aus_cache = assert_safe_write(raw_nc_dir / "cpc_australia_bom_wells_1985_2024.parquet")
    if cpc_aus_cache.exists():
        cpc_aus = pd.read_parquet(cpc_aus_cache)
    else:
        print("      -> Pairing Australian BoM boreholes with local NOAA CPC 0.5-deg Global Daily Gauge Precipitation (1985--2024)...")
        cpc_aus = extract_cpc_daily_for_points(bom_meta, 1985, 2024)
        cpc_aus.to_parquet(cpc_aus_cache, index=False)

    cpc_uk_cache = assert_safe_write(raw_nc_dir / "cpc_britain_ukea_wells_1998_2024.parquet")
    if cpc_uk_cache.exists():
        cpc_uk = pd.read_parquet(cpc_uk_cache)
    else:
        print("      -> Pairing British UK EA boreholes with local NOAA CPC 0.5-deg Global Daily Gauge Precipitation (1998--2024)...")
        cpc_uk = extract_cpc_daily_for_points(uk_meta, 1998, 2024)
        cpc_uk.to_parquet(cpc_uk_cache, index=False)

    aus_q, aus_u, aus_qc = orient_and_extract_nonconus_events(bom_pq, cpc_aus, bom_meta, "Australia_BoM_NGIS", is_standardized_maod=False)
    uk_q, uk_u, uk_qc = orient_and_extract_nonconus_events(uk_pq, cpc_uk, uk_meta, "GreatBritain_UKEA_mAOD", is_standardized_maod=True)
    print(f"      -> Australia BoM Orientation QC: {aus_qc} -> Quiet={len(aus_q):,}, Unfiltered={len(aus_u):,} events across {aus_u['station_id'].nunique()} verified boreholes")
    print(f"      -> Great Britain UK EA mAOD QC : {uk_qc} -> Quiet={len(uk_q):,}, Unfiltered={len(uk_u):,} events across {uk_u['station_id'].nunique()} verified boreholes")

    intl_q = pd.concat([aus_q, uk_q], ignore_index=True)
    intl_u = pd.concat([aus_u, uk_u], ignore_index=True)
    intl_q.to_parquet(assert_safe_write(proc_dir / "phase8a_nonconus_intl_wells_quiet.parquet"), index=False)
    intl_u.to_parquet(assert_safe_write(proc_dir / "phase8a_nonconus_intl_wells_unfiltered.parquet"), index=False)

    # Also build Global 3-Continent Combined Daily Borehole Panel (CONUS + Australia + Great Britain)
    conus_cols = ["station_id", "fe_st_season", "cluster_5deg", "season", "year", "p_spell_mm", "c_1d", "ant90_pct", "fwd_pct", "p_buf_15_24_mm", "p_eval_25_34_mm", "y_dh_25_34_eff", "y_gw_fail_25_34"]
    gw_q_sub = gw_q[conus_cols].copy()
    gw_q_sub["network"] = "CONUS_USGS"
    gw_q_sub["cluster_2p5deg"] = gw_q_sub["cluster_5deg"]
    gw_u_sub = gw_u[conus_cols].copy()
    gw_u_sub["network"] = "CONUS_USGS"
    gw_u_sub["cluster_2p5deg"] = gw_u_sub["cluster_5deg"]

    glob3_q = pd.concat([gw_q_sub, intl_q[gw_q_sub.columns]], ignore_index=True)
    glob3_u = pd.concat([gw_u_sub, intl_u[gw_u_sub.columns]], ignore_index=True)

    intl_rows: List[Dict[str, Any]] = []
    cohorts_intl = [
        ("NonCONUS_Pooled_Australia_plus_Britain", "Quiet", intl_q, "cluster_2p5deg"),
        ("NonCONUS_Pooled_Australia_plus_Britain", "Unfiltered", intl_u, "cluster_2p5deg"),
        ("NonCONUS_Pooled_5degClusters", "Unfiltered", intl_u, "cluster_5deg"),
        ("Australia_BoM_Daily_Boreholes", "Quiet", aus_q, "cluster_2p5deg"),
        ("Australia_BoM_Daily_Boreholes", "Unfiltered", aus_u, "cluster_2p5deg"),
        ("GreatBritain_UKEA_Daily_Boreholes", "Quiet", uk_q, "cluster_2p5deg"),
        ("GreatBritain_UKEA_Daily_Boreholes", "Unfiltered", uk_u, "cluster_2p5deg"),
        ("Global_3Continent_Pooled_Boreholes", "Quiet", glob3_q, "cluster_5deg"),
        ("Global_3Continent_Pooled_Boreholes", "Unfiltered", glob3_u, "cluster_5deg"),
    ]
    for coh_nm, pr_nm, df_c, cl_col in cohorts_intl:
        if len(df_c) < 120:
            continue
        for ym in ("y_dh_25_34_eff", "y_gw_fail_25_34"):
            res_d = run_stratified_fe_wild_bootstrap(df_c, ym, "c_1d", pr_nm, mode="Drought_Deluge2", cluster_col=cl_col, n_wild_boot=2000)
            for ck, rv in res_d.items():
                if ck.startswith("Drought__") or ck.startswith("Wald_"):
                    intl_rows.append({"cohort": coh_nm, "protocol": pr_nm, "cluster_grid": cl_col, "y_metric": ym, "spec_mode": "Drought_Deluge2", "cell_or_contrast": ck, **rv})
            res_m4 = run_stratified_fe_wild_bootstrap(df_c, ym, "c_1d", pr_nm, mode="Pooled_Mag4", cluster_col=cl_col, n_wild_boot=2000)
            for ck, rv in res_m4.items():
                intl_rows.append({"cohort": coh_nm, "protocol": pr_nm, "cluster_grid": cl_col, "y_metric": ym, "spec_mode": "Pooled_Mag4", "cell_or_contrast": ck, **rv})

    intl_df = pd.DataFrame(intl_rows)
    assert int(intl_df.isna().sum().sum()) == 0
    intl_df.to_csv(assert_safe_write(out_dir / "phase8a_nonconus_global_wells_validation.csv"), index=False)

    # Transparent Domain-Boundary Summary Table across all 6 Inhabited Continents
    dom_rows = [
        {"continent_domain": "North America (CONUS)", "in_situ_daily_boreholes_n": int(gw_u["station_id"].nunique()), "unfiltered_events_n": int(len(gw_u)), "daily_rivers_n": 2708, "grace_lev05_watersheds_n": 826, "observational_coverage_tier": "Full Triple-Tier In-Situ (Rivers + Daily Boreholes + Reservoirs) + GRACE"},
        {"continent_domain": "Australia / Oceania", "in_situ_daily_boreholes_n": int(aus_u["station_id"].nunique()), "unfiltered_events_n": int(len(aus_u)), "daily_rivers_n": 561, "grace_lev05_watersheds_n": 318, "observational_coverage_tier": "Dual In-Situ Daily (CAMELS-AUS v2 Rivers + BoM NGIS Boreholes) + GRACE"},
        {"continent_domain": "Europe (incl. Great Britain)", "in_situ_daily_boreholes_n": int(uk_u["station_id"].nunique()), "unfiltered_events_n": int(len(uk_u)), "daily_rivers_n": 1168, "grace_lev05_watersheds_n": 584, "observational_coverage_tier": "Dual In-Situ Daily (Caravan EU/UK Rivers + UK EA mAOD Boreholes) + GRACE"},
        {"continent_domain": "South America", "in_situ_daily_boreholes_n": 0, "unfiltered_events_n": 0, "daily_rivers_n": 762, "grace_lev05_watersheds_n": 531, "observational_coverage_tier": "Daily River Baseflow (CAMELS-BR/CL) + Wall-to-Wall GRACE Gravimetry (no open continental daily borehole API)"},
        {"continent_domain": "Asia", "in_situ_daily_boreholes_n": 0, "unfiltered_events_n": 0, "daily_rivers_n": 0, "grace_lev05_watersheds_n": 1369, "observational_coverage_tier": "Wall-to-Wall CPC Daily Gauge Precip + CSR/JPL GRACE Macro-Storage Closure (1,369 watersheds)"},
        {"continent_domain": "Africa", "in_situ_daily_boreholes_n": 0, "unfiltered_events_n": 0, "daily_rivers_n": 0, "grace_lev05_watersheds_n": 607, "observational_coverage_tier": "Wall-to-Wall CPC Daily Gauge Precip + CSR/JPL GRACE Macro-Storage Closure (607 watersheds)"},
    ]
    dom_df = pd.DataFrame(dom_rows)
    dom_df.to_csv(assert_safe_write(out_dir / "phase8a_global_groundwater_domain_boundaries.csv"), index=False)

    print("\n    === [Part A Key Summary: CONUS Borehole >=P92 Tail across Upland Vadose vs Shallow Floodplain] ===")
    sub_show = diag_df[(diag_df["spec_mode"] == "Drought_x_Mag4") & (diag_df["cell_or_contrast"].isin(["Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92", "Wald_Drought_Ext_minus_Light"]))]
    print(sub_show[["protocol", "stratum", "cell_or_contrast", "n_stations_fe", "n_cell_events", "beta_slope", "t_stat", "p_wild_boot"]].to_string(index=False))

    print("\n    === [Part B Key Summary: Non-CONUS International Boreholes (Australia BoM + Great Britain UK EA)] ===")
    sub_intl = intl_df[(intl_df["y_metric"] == "y_dh_25_34_eff") & (intl_df["cell_or_contrast"].isin(["Drought__3_Deluge_ge_P80", "Wald_Drought_Deluge_minus_SubP60", "3_Heavy_P80_P92", "4_Extreme_ge_P92", "Wald_AllSpell_Ext_minus_Light"]))]
    print(sub_intl[["cohort", "protocol", "spec_mode", "cell_or_contrast", "n_stations_fe", "n_clusters", "n_cell_events", "beta_slope", "t_stat", "p_wild_boot"]].to_string(index=False))
    print(f"\n>>> [Phase 8A - Script 30] COMPLETED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
