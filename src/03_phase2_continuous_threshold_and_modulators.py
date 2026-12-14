#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 2 — Script 03: Continuous Phase-Transition Threshold P* & Hydrogeological Moderators
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : ZERO access in this script (uses locked Phase 1 parquets).
  3. ZERO biological variables loaded, computed, or mentioned.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import hashlib
import json
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy import stats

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


# ==============================================================================
# 1. NATURAL CUBIC SPLINE BASIS (SELF-CONTAINED, EXACT)
# ==============================================================================
def natural_cubic_spline_basis(x: np.ndarray, knots: np.ndarray) -> np.ndarray:
    """
    Construct natural cubic spline basis functions (excluding intercept; returns K-1 columns
    for K total knots including boundary knots k_1 and k_K).
    """
    x_arr = np.asarray(x, dtype=np.float64)
    k = np.sort(np.asarray(knots, dtype=np.float64))
    K = len(k)
    if K < 3:
        raise ValueError("Need at least 3 knots for natural cubic spline.")

    def _dk(u: np.ndarray, kj: float) -> np.ndarray:
        t1 = np.maximum(0.0, u - kj) ** 3
        t2 = np.maximum(0.0, u - k[-1]) ** 3
        return (t1 - t2) / max(k[-1] - kj, 1e-12)

    cols = [x_arr]
    d_last = _dk(x_arr, k[-2])
    for j in range(K - 2):
        cols.append(_dk(x_arr, k[j]) - d_last)
    return np.column_stack(cols)


# ==============================================================================
# 2. JOINT FULL-PANEL FE 20-BIN INTERACTION OLS (CR1 5-DEG SPATIAL CLUSTER SEs)
# ==============================================================================
def pooled_fe_bin_curve(
    df_full: pd.DataFrame,
    y_col: str,
    focal_col: str,
    bin_col: str,
    fe_col: str,
    cluster_col: str,
    focal_mask: Optional[pd.Series] = None,
    min_cell_n: int = 35,
    min_cells: int = 2,
) -> List[Dict[str, Any]]:
    """
    Jointly absorbs Station x Season FEs across the full panel (consistent with Phase 1
    02b_phase1_pooled_interaction_lock.py) while estimating bin-specific C15 slopes and
    bin-specific volume controls (ctrl_p1, ctrl_logp, ctrl_ptail) inside focal_mask, plus
    a complement cell when focal_mask is a subset (e.g. Drought antecedent spells).
    """
    req = [y_col, focal_col, bin_col, "fwd15_pct", "p15_mm", "ctrl_p1", "ctrl_logp", "ctrl_ptail", fe_col, cluster_col]
    sub = df_full[req].copy()
    if focal_mask is not None:
        sub["_is_focal"] = focal_mask.reindex(sub.index).fillna(False).values
    else:
        sub["_is_focal"] = True

    sub = sub.replace([np.inf, -np.inf], np.nan).dropna().copy()
    fe_cnt = sub.groupby(fe_col)[y_col].transform("count")
    sub = sub[fe_cnt >= 2].copy()
    if len(sub) < 300:
        return []

    sub["_eff_cell"] = np.where(sub["_is_focal"], sub[bin_col].astype(str), "__COMPLEMENT__")
    focal_cells = sorted([
        c for c in sub.loc[sub["_is_focal"], "_eff_cell"].unique()
        if int((sub["_eff_cell"] == c).sum()) >= min_cell_n
    ])
    if len(focal_cells) < min_cells:
        return []

    has_comp = int((sub["_eff_cell"] == "__COMPLEMENT__").sum()) >= min_cell_n
    all_cells = focal_cells + (["__COMPLEMENT__"] if has_comp else [])
    sub = sub[sub["_eff_cell"].isin(all_cells)].copy()

    fe_cnt2 = sub.groupby(fe_col)[y_col].transform("count")
    sub = sub[fe_cnt2 >= 2].copy()

    slope_names: List[str] = []
    ctrl_names: List[str] = []
    cell_meta: Dict[str, Dict[str, float]] = {}

    for idx_c, cname in enumerate(all_cells):
        m_bool = (sub["_eff_cell"] == cname).values
        mask = m_bool.astype(np.float64)
        c_sub = sub.loc[m_bool]
        if cname != "__COMPLEMENT__":
            cell_meta[cname] = {
                "pct_median": float(c_sub["fwd15_pct"].median()),
                "pct_mean": float(c_sub["fwd15_pct"].mean()),
                "p15_median_mm": float(c_sub["p15_mm"].median()),
                "n_events": int(len(c_sub)),
                "y_mean": float(c_sub[y_col].mean()),
            }
        sname = f"slp__{cname}"
        sub[sname] = (sub[focal_col].values - float(c_sub[focal_col].mean())) * mask
        slope_names.append(sname)

        if idx_c > 0:
            iname = f"int__{cname}"
            sub[iname] = mask
            ctrl_names.append(iname)

        for vc in ("ctrl_p1", "ctrl_logp", "ctrl_ptail"):
            v_mean = float(c_sub[vc].mean())
            if float(c_sub[vc].std()) > 1e-7:
                vname = f"{vc}__{cname}"
                sub[vname] = (sub[vc].values - v_mean) * mask
                ctrl_names.append(vname)

    x_names = slope_names + ctrl_names
    all_num = [y_col] + x_names
    dm = sub[all_num] - sub.groupby(fe_col)[all_num].transform("mean")
    y = dm[y_col].values.astype(np.float64)
    X = dm[x_names].values.astype(np.float64)

    n_obs, k = X.shape
    n_fe = int(sub[fe_col].nunique())
    n_clust = int(sub[cluster_col].nunique())
    if n_clust < 10 or (n_obs - n_fe - k) < 30:
        return []

    XtX_inv = np.linalg.pinv(X.T @ X)
    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta

    clust_codes = pd.Categorical(sub[cluster_col]).codes
    clust_sums = np.zeros((n_clust, k), dtype=np.float64)
    np.add.at(clust_sums, clust_codes, X * resid[:, None])

    dof_resid = max(1, n_obs - n_fe - k)
    c_adj = (n_clust / max(1.0, n_clust - 1.0)) * ((n_obs - 1.0) / dof_resid)
    cov_cr1 = c_adj * (XtX_inv @ (clust_sums.T @ clust_sums) @ XtX_inv)

    rows: List[Dict[str, Any]] = []
    for j, cname in enumerate(focal_cells):
        b_val = float(beta[j])
        se_val = float(np.sqrt(max(cov_cr1[j, j], 1e-18)))
        t_val = b_val / se_val
        p_val = float(2.0 * stats.t.sf(abs(t_val), df=max(1, n_clust - 1)))
        cm = cell_meta[cname]
        rows.append({
            "y_metric": y_col,
            "bin_label": cname,
            "bin_order": j + 1,
            "fwd15_pct_median": round(cm["pct_median"], 4),
            "fwd15_pct_mean": round(cm["pct_mean"], 4),
            "p15_median_mm": round(cm["p15_median_mm"], 2),
            "n_bin_events": int(cm["n_events"]),
            "n_panel_events": int(n_obs),
            "n_clusters": int(n_clust),
            "bin_y_mean": round(cm["y_mean"], 5),
            "beta_c15": round(b_val, 5),
            "se_cluster": round(se_val, 5),
            "ci95_lo": round(b_val - 1.96 * se_val, 5),
            "ci95_hi": round(b_val + 1.96 * se_val, 5),
            "t_stat": round(t_val, 3),
            "p_value": p_val,
        })
    return rows


# ==============================================================================
# 3. CONTINUOUS NATURAL CUBIC SPLINE PHASE CURVE + 1,000x 5-DEG BLOCK BOOTSTRAP
# ==============================================================================
def find_root_crossing(grid_p: np.ndarray, curve: np.ndarray, direction: str) -> float:
    mask = (grid_p >= 0.20) & (grid_p <= 0.99)
    gp = grid_p[mask]
    cv = curve[mask]

    candidates: List[float] = []
    for i in range(len(gp) - 1):
        y0, y1 = cv[i], cv[i + 1]
        if direction == "pos_to_neg" and (y0 >= 0.0 and y1 < 0.0):
            frac = y0 / max(y0 - y1, 1e-15)
            candidates.append(float(gp[i] + frac * (gp[i + 1] - gp[i])))
        elif direction == "neg_to_pos" and (y0 <= 0.0 and y1 > 0.0):
            frac = (-y0) / max(y1 - y0, 1e-15)
            candidates.append(float(gp[i] + frac * (gp[i + 1] - gp[i])))

    if not candidates:
        return np.nan
    return candidates[-1] if direction == "pos_to_neg" else candidates[0]


def find_sig_onset(grid_p: np.ndarray, t_curve: np.ndarray, direction: str, t_crit: float = 1.96) -> float:
    """
    Find lowest percentile p >= 0.30 where |t(p)| crosses t_crit in the expected direction.
    """
    mask = (grid_p >= 0.30) & (grid_p <= 0.99)
    gp = grid_p[mask]
    tv = t_curve[mask]
    target = (-tv) if direction == "pos_to_neg" else tv

    for i in range(len(gp) - 1):
        if target[i] < t_crit and target[i + 1] >= t_crit:
            if np.mean(target[i + 1 :] > 0.0) >= 0.70:
                frac = (t_crit - target[i]) / max(target[i + 1] - target[i], 1e-15)
                return float(gp[i] + frac * (gp[i + 1] - gp[i]))
    if np.all(target >= t_crit):
        return float(gp[0])
    # Fallback: if peak |t| exceeds t_crit in a finite interior band (e.g., P80-P93 before extreme-tail SE widening),
    # report the first entry into >= t_crit
    above = np.where(target >= t_crit)[0]
    if len(above) > 0:
        idx0 = int(above[0])
        if idx0 == 0:
            return float(gp[0])
        frac = (t_crit - target[idx0 - 1]) / max(target[idx0] - target[idx0 - 1], 1e-15)
        return float(gp[idx0 - 1] + frac * (gp[idx0] - gp[idx0 - 1]))
    return np.nan


def estimate_continuous_spline_and_bootstrap(
    df_full: pd.DataFrame,
    y_col: str,
    focal_col: str,
    fe_col: str,
    cluster_col: str,
    direction: str,
    focal_mask: Optional[pd.Series] = None,
    knots: Tuple[float, ...] = (0.20, 0.52, 0.74, 0.88, 0.98),
    n_boot: int = 1000,
    seed: int = SEED,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Jointly absorbs Station x Season FE across the full panel while estimating the continuous
    natural cubic spline phase curve beta(p) on focal spells (All spells or Drought antecedent spells,
    with separate spline + volume controls on NonDrought complement spells when focal_mask is given).
    """
    req = [y_col, focal_col, "fwd15_pct", "p15_mm", "ctrl_p1", "ctrl_logp", "ctrl_ptail", fe_col, cluster_col]
    sub = df_full[req].copy()
    if focal_mask is not None:
        sub["_is_focal"] = focal_mask.reindex(sub.index).fillna(False).values
        has_comp = True
    else:
        sub["_is_focal"] = True
        has_comp = False

    sub = sub.replace([np.inf, -np.inf], np.nan).dropna().copy()
    fe_cnt = sub.groupby(fe_col)[y_col].transform("count")
    sub = sub[fe_cnt >= 2].copy()

    max_clust_per_fe = int(sub.groupby(fe_col)[cluster_col].nunique().max())
    if max_clust_per_fe != 1:
        raise RuntimeError(f"FE group spans multiple clusters ({max_clust_per_fe}); block bootstrap shortcut invalid.")

    m_foc = sub["_is_focal"].values.astype(np.float64)
    m_cmp = 1.0 - m_foc
    p_val = sub["fwd15_pct"].values.astype(np.float64)
    c_val = sub[focal_col].values.astype(np.float64)

    c_foc_mean = float(np.mean(c_val[sub["_is_focal"].values]))
    c_foc = (c_val - c_foc_mean) * m_foc

    knots_arr = np.array(knots, dtype=np.float64)
    B = natural_cubic_spline_basis(p_val, knots_arr)
    M = B.shape[1]

    # Focal spline parameters: [1, B_1(p), ..., B_M(p)] * c_foc
    F_focal = np.column_stack([c_foc] + [B[:, m] * c_foc for m in range(M)])
    n_focal = F_focal.shape[1]

    c_p1 = sub["ctrl_p1"].values.astype(np.float64)
    c_lp = sub["ctrl_logp"].values.astype(np.float64)
    c_pt = sub["ctrl_ptail"].values.astype(np.float64)

    ctrl_cols = (
        [B[:, m] * m_foc for m in range(M)]
        + [c_p1 * m_foc, c_lp * m_foc, c_pt * m_foc]
        + [B[:, m] * c_lp * m_foc for m in range(M)]
        + [B[:, m] * c_p1 * m_foc for m in range(M)]
        + [p_val * c_pt * m_foc]
    )
    if has_comp and np.sum(m_cmp) >= 50:
        c_cmp_mean = float(np.mean(c_val[~sub["_is_focal"].values]))
        c_cmp = (c_val - c_cmp_mean) * m_cmp
        ctrl_cols.extend(
            [m_cmp, c_cmp]
            + [B[:, m] * c_cmp for m in range(M)]
            + [B[:, m] * m_cmp for m in range(M)]
            + [c_p1 * m_cmp, c_lp * m_cmp, c_pt * m_cmp]
            + [B[:, m] * c_lp * m_cmp for m in range(M)]
            + [B[:, m] * c_p1 * m_cmp for m in range(M)]
        )

    X_raw = np.column_stack([F_focal] + ctrl_cols)
    y_raw = sub[y_col].values.astype(np.float64)

    fe_codes, _ = pd.factorize(sub[fe_col], sort=False)
    n_fe = int(fe_codes.max() + 1)
    counts = np.bincount(fe_codes).astype(np.float64)

    y_sum = np.bincount(fe_codes, weights=y_raw)
    y = y_raw - (y_sum / counts)[fe_codes]

    k = X_raw.shape[1]
    X = np.empty_like(X_raw)
    for j in range(k):
        xj_sum = np.bincount(fe_codes, weights=X_raw[:, j])
        X[:, j] = X_raw[:, j] - (xj_sum / counts)[fe_codes]

    n_obs = len(y)
    n_focal_obs = int(np.sum(sub["_is_focal"].values))
    clust_codes, clust_uniques = pd.factorize(sub[cluster_col], sort=True)
    n_clust = len(clust_uniques)

    XtX = X.T @ X
    Xty = X.T @ y
    XtX_inv = np.linalg.pinv(XtX)
    beta_hat = XtX_inv @ Xty
    resid = y - X @ beta_hat

    clust_scores = np.zeros((n_clust, k), dtype=np.float64)
    np.add.at(clust_scores, clust_codes, X * resid[:, None])
    dof_resid = max(1, n_obs - n_fe - k)
    c_adj = (n_clust / max(1.0, n_clust - 1.0)) * ((n_obs - 1.0) / dof_resid)
    cov_cr1 = c_adj * (XtX_inv @ (clust_scores.T @ clust_scores) @ XtX_inv)

    theta_hat = beta_hat[:n_focal]
    cov_theta_cr1 = cov_cr1[:n_focal, :n_focal]

    XtX_g = np.zeros((n_clust, k, k), dtype=np.float64)
    Xty_g = np.zeros((n_clust, k), dtype=np.float64)
    for g in range(n_clust):
        mg = clust_codes == g
        Xg = X[mg]
        yg = y[mg]
        XtX_g[g] = Xg.T @ Xg
        Xty_g[g] = Xg.T @ yg

    grid_p = np.round(np.arange(0.05, 0.995, 0.005), 4)
    B_grid = natural_cubic_spline_basis(grid_p, knots_arr)
    G_eval = np.column_stack([np.ones(len(grid_p)), B_grid])

    curve_hat = G_eval @ theta_hat
    se_cr1_grid = np.sqrt(np.maximum(np.einsum("ij,jk,ik->i", G_eval, cov_theta_cr1, G_eval), 1e-18))
    t_cr1_grid = curve_hat / se_cr1_grid
    p_cr1_grid = 2.0 * stats.t.sf(np.abs(t_cr1_grid), df=max(1, n_clust - 1))

    t_crit_95 = float(stats.t.isf(0.025, df=max(1, n_clust - 1)))
    p_star_zero = find_root_crossing(grid_p, curve_hat, direction=direction)
    p_star_sig = find_sig_onset(grid_p, t_cr1_grid, direction=direction, t_crit=t_crit_95)

    rng = np.random.default_rng(seed)
    boot_curves = np.empty((n_boot, len(grid_p)), dtype=np.float64)
    boot_pstar = np.full(n_boot, np.nan, dtype=np.float64)

    for b in range(n_boot):
        sampled = rng.integers(0, n_clust, size=n_clust)
        w = np.bincount(sampled, minlength=n_clust).astype(np.float64)
        XtX_b = np.tensordot(w, XtX_g, axes=([0], [0]))
        Xty_b = w @ Xty_g
        beta_b = np.linalg.pinv(XtX_b) @ Xty_b
        cb = G_eval @ beta_b[:n_focal]
        boot_curves[b] = cb
        boot_pstar[b] = find_root_crossing(grid_p, cb, direction=direction)

    boot_lo = np.percentile(boot_curves, 2.5, axis=0)
    boot_hi = np.percentile(boot_curves, 97.5, axis=0)
    boot_se = np.std(boot_curves, axis=0, ddof=1)

    valid_ps = boot_pstar[np.isfinite(boot_pstar)]
    pstar_ci_lo = float(np.percentile(valid_ps, 2.5)) if len(valid_ps) >= 50 else np.nan
    pstar_ci_hi = float(np.percentile(valid_ps, 97.5)) if len(valid_ps) >= 50 else np.nan
    pstar_boot_med = float(np.median(valid_ps)) if len(valid_ps) >= 50 else np.nan
    pstar_boot_se = float(np.std(valid_ps, ddof=1)) if len(valid_ps) >= 50 else np.nan

    foc_sub = sub.loc[sub["_is_focal"].values]
    p15_at_pstar = np.nan
    if np.isfinite(p_star_zero):
        near = foc_sub[np.abs(foc_sub["fwd15_pct"] - p_star_zero) <= 0.015]
        if len(near) >= 20:
            p15_at_pstar = float(near["p15_mm"].median())

    curve_df = pd.DataFrame({
        "y_metric": y_col,
        "fwd15_pct": grid_p,
        "beta_spline": np.round(curve_hat, 6),
        "se_cr1": np.round(se_cr1_grid, 6),
        "t_cr1": np.round(t_cr1_grid, 4),
        "p_cr1": p_cr1_grid,
        "boot_se": np.round(boot_se, 6),
        "boot_ci95_lo": np.round(boot_lo, 6),
        "boot_ci95_hi": np.round(boot_hi, 6),
    })

    idx_95 = int(np.argmin(np.abs(grid_p - 0.95)))
    idx_88 = int(np.argmin(np.abs(grid_p - 0.88)))
    idx_50 = int(np.argmin(np.abs(grid_p - 0.50)))
    diff_95_50 = float(curve_hat[idx_95] - curve_hat[idx_50])
    boot_diff = boot_curves[:, idx_95] - boot_curves[:, idx_50]
    se_diff = float(np.std(boot_diff, ddof=1))
    t_diff = diff_95_50 / max(se_diff, 1e-12)
    p_diff = float(2.0 * stats.t.sf(abs(t_diff), df=max(1, n_clust - 1)))

    summary_info = {
        "y_metric": y_col,
        "direction_expected": direction,
        "n_focal_events": int(n_focal_obs),
        "n_panel_events": int(n_obs),
        "n_fe_groups": int(n_fe),
        "n_clusters_5deg": int(n_clust),
        "p_star_zero_crossing": round(float(p_star_zero), 4) if np.isfinite(p_star_zero) else -1.0,
        "p_star_boot_median": round(pstar_boot_med, 4) if np.isfinite(pstar_boot_med) else -1.0,
        "p_star_boot_se": round(pstar_boot_se, 4) if np.isfinite(pstar_boot_se) else -1.0,
        "p_star_boot_ci95_lo": round(pstar_ci_lo, 4) if np.isfinite(pstar_ci_lo) else -1.0,
        "p_star_boot_ci95_hi": round(pstar_ci_hi, 4) if np.isfinite(pstar_ci_hi) else -1.0,
        "p_star_valid_boot_share": round(len(valid_ps) / float(n_boot), 4),
        "p_star_sig_95_onset": round(float(p_star_sig), 4) if np.isfinite(p_star_sig) else -1.0,
        "median_p15_mm_at_pstar": round(p15_at_pstar, 2) if np.isfinite(p15_at_pstar) else -1.0,
        "beta_at_P50": round(float(curve_hat[idx_50]), 5),
        "t_at_P50": round(float(t_cr1_grid[idx_50]), 3),
        "beta_at_P88": round(float(curve_hat[idx_88]), 5),
        "t_at_P88": round(float(t_cr1_grid[idx_88]), 3),
        "beta_at_P95": round(float(curve_hat[idx_95]), 5),
        "t_at_P95": round(float(t_cr1_grid[idx_95]), 3),
        "delta_beta_P95_minus_P50": round(diff_95_50, 5),
        "t_delta_P95_minus_P50": round(t_diff, 3),
        "p_delta_P95_minus_P50": p_diff,
    }
    return curve_df, summary_info


# ==============================================================================
# 4. PHYSICAL HYDROGEOLOGICAL MODERATORS UNDER DELUGE SPELLS (JOINT FULL-PANEL FE)
# ==============================================================================
def test_physical_moderator_joint_fe(
    df_full: pd.DataFrame,
    deluge_mask: pd.Series,
    y_col: str,
    focal_col: str,
    mod_col: str,
    mod_label: str,
    fe_col: str,
    cluster_col: str,
    log_transform: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Jointly absorbs Station x Season FE across the full panel (consistent with Phase 1) while
    estimating Deluge (fwd15_pct >= 0.80, All or Drought) concentration slope AND continuous
    standardized physical moderator interaction (C15 * Z_mod), controlling separately in Deluge
    and Non-Deluge spells for storm volume (ctrl_p1, ctrl_logp, ctrl_ptail) and their Z_mod interactions.
    Also reports Low vs High physical regime subgroup Deluge slopes with zero NaNs.
    """
    req = [y_col, focal_col, mod_col, "station_id", "fwd15_pct", "p15_mm", "ctrl_p1", "ctrl_logp", "ctrl_ptail", fe_col, cluster_col]
    sub = df_full[req].copy()
    sub["_is_deluge"] = deluge_mask.reindex(sub.index).fillna(False).values
    sub[mod_col] = pd.to_numeric(sub[mod_col], errors="coerce")
    sub = sub.replace([np.inf, -np.inf], np.nan).dropna().copy()
    fe_cnt = sub.groupby(fe_col)[y_col].transform("count")
    sub = sub[fe_cnt >= 2].copy()

    n_deluge = int(sub["_is_deluge"].sum())
    if n_deluge < 250:
        return None

    raw_m = sub[mod_col].values.astype(np.float64)
    m_val = np.log1p(np.maximum(raw_m, 0.0)) if log_transform else raw_m

    st_mod = sub.groupby("station_id")[mod_col].first()
    st_m_trans = np.log1p(np.maximum(st_mod.values.astype(np.float64), 0.0)) if log_transform else st_mod.values.astype(np.float64)
    m_mean = float(np.mean(st_m_trans))
    m_sd = float(np.std(st_m_trans, ddof=1))
    if m_sd < 1e-8:
        return None
    z_mod = (m_val - m_mean) / m_sd

    d_mask = sub["_is_deluge"].values.astype(np.float64)
    nd_mask = 1.0 - d_mask

    c_val = sub[focal_col].values.astype(np.float64)
    c_del_mean = float(np.mean(c_val[sub["_is_deluge"].values]))
    c_nd_mean = float(np.mean(c_val[~sub["_is_deluge"].values]))

    c_del = (c_val - c_del_mean) * d_mask
    c_nd = (c_val - c_nd_mean) * nd_mask

    p1 = sub["ctrl_p1"].values.astype(np.float64)
    lp = sub["ctrl_logp"].values.astype(np.float64)
    pt = sub["ctrl_ptail"].values.astype(np.float64)

    X_dict = {
        "c15_deluge": c_del,
        "c15_deluge_x_zmod": c_del * z_mod,
        "int_deluge": d_mask,
        "int_deluge_x_zmod": d_mask * z_mod,
        "p1_del": p1 * d_mask,
        "lp_del": lp * d_mask,
        "pt_del": pt * d_mask,
        "p1_del_z": p1 * d_mask * z_mod,
        "lp_del_z": lp * d_mask * z_mod,
        "pt_del_z": pt * d_mask * z_mod,
        "c15_nondel": c_nd,
        "c15_nondel_z": c_nd * z_mod,
        "p1_nd": p1 * nd_mask,
        "lp_nd": lp * nd_mask,
        "pt_nd": pt * nd_mask,
        "lp_nd_z": lp * nd_mask * z_mod,
    }
    x_cols = list(X_dict.keys())
    for k_name, arr_v in X_dict.items():
        sub[k_name] = arr_v

    all_num = [y_col] + x_cols
    dm = sub[all_num] - sub.groupby(fe_col)[all_num].transform("mean")
    y = dm[y_col].values.astype(np.float64)
    X = dm[x_cols].values.astype(np.float64)

    n_obs, k = X.shape
    n_fe = int(sub[fe_col].nunique())
    n_clust = int(sub[cluster_col].nunique())
    if n_clust < 10 or (n_obs - n_fe - k) < 30:
        return None

    XtX_inv = np.linalg.pinv(X.T @ X)
    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta

    clust_codes = pd.Categorical(sub[cluster_col]).codes
    clust_sums = np.zeros((n_clust, k), dtype=np.float64)
    np.add.at(clust_sums, clust_codes, X * resid[:, None])
    dof_resid = max(1, n_obs - n_fe - k)
    c_adj = (n_clust / max(1.0, n_clust - 1.0)) * ((n_obs - 1.0) / dof_resid)
    cov_cr1 = c_adj * (XtX_inv @ (clust_sums.T @ clust_sums) @ XtX_inv)

    b_main = float(beta[0])
    se_main = float(np.sqrt(max(cov_cr1[0, 0], 1e-18)))
    t_main = b_main / se_main
    p_main = float(2.0 * stats.t.sf(abs(t_main), df=max(1, n_clust - 1)))

    b_int = float(beta[1])
    se_int = float(np.sqrt(max(cov_cr1[1, 1], 1e-18)))
    t_int = b_int / se_int
    p_int = float(2.0 * stats.t.sf(abs(t_int), df=max(1, n_clust - 1)))

    # Subgroup Low vs High physical regime Deluge slopes (joint full-panel FE)
    st_raw_med = float(np.median(st_mod.values))
    if np.sum(st_mod.values == 0.0) > 0.45 * len(st_mod):
        cutoff = 5.0
        sub["mod_regime"] = np.where(raw_m <= cutoff, "1_Low_le_5", "2_High_gt_5")
        lo_label, hi_label = "1_Low_le_5", "2_High_gt_5"
    else:
        cutoff = st_raw_med
        sub["mod_regime"] = np.where(raw_m <= cutoff, "1_Low_Half", "2_High_Half")
        lo_label, hi_label = "1_Low_Half", "2_High_Half"

    rows_hl = pooled_fe_bin_curve(
        sub, y_col, focal_col, "mod_regime", fe_col, cluster_col,
        focal_mask=sub["_is_deluge"], min_cell_n=40, min_cells=2,
    )
    hl_map = {r["bin_label"]: r for r in rows_hl}
    b_lo = float(hl_map[lo_label]["beta_c15"]) if lo_label in hl_map else np.nan
    t_lo = float(hl_map[lo_label]["t_stat"]) if lo_label in hl_map else np.nan
    b_hi = float(hl_map[hi_label]["beta_c15"]) if hi_label in hl_map else np.nan
    t_hi = float(hl_map[hi_label]["t_stat"]) if hi_label in hl_map else np.nan

    return {
        "y_metric": y_col,
        "moderator_col": mod_col,
        "moderator_label": mod_label,
        "log1p_scaled": bool(log_transform),
        "n_deluge_events": int(n_deluge),
        "n_panel_events": int(n_obs),
        "n_stations": int(sub["station_id"].nunique()),
        "n_clusters_5deg": int(n_clust),
        "mod_station_median": round(st_raw_med, 3),
        "mod_station_iqr": round(float(np.percentile(st_mod.values, 75) - np.percentile(st_mod.values, 25)), 3),
        "beta_c15_at_mean": round(b_main, 5),
        "se_c15_at_mean": round(se_main, 5),
        "t_c15_at_mean": round(t_main, 3),
        "p_c15_at_mean": p_main,
        "beta_c15_x_1sd_mod": round(b_int, 5),
        "se_c15_x_1sd_mod": round(se_int, 5),
        "t_c15_x_1sd_mod": round(t_int, 3),
        "p_c15_x_1sd_mod": p_int,
        "split_cutoff": round(cutoff, 3),
        "beta_low_regime": round(b_lo, 5),
        "t_low_regime": round(t_lo, 3),
        "beta_high_regime": round(b_hi, 5),
        "t_high_regime": round(t_hi, 3),
    }


def add_20_bins(df: pd.DataFrame, mask: Optional[pd.Series] = None) -> pd.DataFrame:
    out = df.copy()
    edges_nom = np.linspace(0.0, 1.0, 21)
    idx_nom = np.clip(np.digitize(out["fwd15_pct"].values, edges_nom, right=True) - 1, 0, 19)
    labels_nom = [f"P{int(round((i + 1) * 5)):02d}" if i < 19 else "P95_plus" for i in range(20)]
    out["bin20_nominal"] = [labels_nom[i] for i in idx_nom]

    if mask is None:
        ranks = out["fwd15_pct"].rank(method="first") / float(len(out) + 1.0)
        idx_emp = np.clip(np.floor(ranks * 20.0).astype(int), 0, 19)
        out["bin20_quantile"] = [f"Q{i + 1:02d}_P{int(i * 5):02d}_{int((i + 1) * 5):02d}" for i in idx_emp]
    else:
        out["bin20_quantile"] = "Q00"
        m_idx = out.index[mask]
        ranks = out.loc[m_idx, "fwd15_pct"].rank(method="first") / float(len(m_idx) + 1.0)
        idx_emp = np.clip(np.floor(ranks * 20.0).astype(int), 0, 19)
        out.loc[m_idx, "bin20_quantile"] = [f"Q{i + 1:02d}_P{int(i * 5):02d}_{int((i + 1) * 5):02d}" for i in idx_emp]
    return out


def main() -> None:
    t0 = time.time()
    p1_dir = WORKSPACE_ROOT / "outputs" / "phase1"
    p2_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase2")
    p2_dir.mkdir(parents=True, exist_ok=True)

    # Strictly physical / hydrogeological columns ONLY (zero biological columns loaded)
    t1_cols = [
        "station_id", "year", "season", "fe_st_season", "cluster_5deg",
        "ant90_pct", "fwd15_pct", "p15_mm", "ptail_mm", "c15_1d",
        "ctrl_p1", "ctrl_logp", "ctrl_ptail",
        "y_qlow_lag_eff", "y_qb_lag_eff", "y_qpeak_eff",
        "cly_pc_sav_x", "snd_pc_sav_x", "slope_deg_x", "kar_pct_x",
        "ai_oudin", "dor_pct_x", "gwt_cm_sav",
    ]
    t2_cols = [
        "station_id", "year", "season", "fe_st_season", "cluster_5deg",
        "ant90_pct", "fwd15_pct", "p15_mm", "ptail_mm", "c15_1d",
        "ctrl_p1", "ctrl_logp", "ctrl_ptail",
        "y_dh_eff", "y_gw_fail",
        "clay_pct", "sand_pct", "slope_deg", "kar_pct",
        "ai_oudin", "dor_pct", "mean_depth_m",
    ]

    print(">>> [Phase 2 - Script 03] Loading locked Phase 1 event panels (zero biological variables) ...")
    t1 = pd.read_parquet(p1_dir / "phase1_tier1_4638_anchored_events.parquet", columns=t1_cols)
    t2 = pd.read_parquet(p1_dir / "phase1_tier2_1816_anchored_events.parquet", columns=t2_cols)
    print(f"    Tier 1: {len(t1):,} spells ({t1['station_id'].nunique():,} basins, {t1['cluster_5deg'].nunique()} 5-deg clusters)")
    print(f"    Tier 2: {len(t2):,} spells ({t2['station_id'].nunique():,} wells, {t2['cluster_5deg'].nunique()} 5-deg clusters)")

    # ==========================================================================
    # PART A: 20-BIN CURVES & CONTINUOUS SPLINE CROSSOVER P* (1,000x BOOTSTRAP)
    # ==========================================================================
    bin_rows: List[Dict[str, Any]] = []
    spline_dfs: List[pd.DataFrame] = []
    crossover_rows: List[Dict[str, Any]] = []

    specs = [
        ("Tier1_Caravan", t1, "y_qlow_lag_eff", "pos_to_neg"),
        ("Tier1_Caravan", t1, "y_qb_lag_eff", "pos_to_neg"),
        ("Tier1_Caravan", t1, "y_qpeak_eff", "neg_to_pos"),
        ("Tier2_USGS_GW", t2, "y_dh_eff", "pos_to_neg"),
    ]

    for tier_name, df_src, ym, dir_exp in specs:
        for ant_regime, fmask in [
            ("All_Spells", None),
            ("Drought_Antecedent_le_P25", df_src["ant90_pct"] <= 0.25),
        ]:
            df_binned = add_20_bins(df_src, mask=fmask)
            n_foc = len(df_src) if fmask is None else int(fmask.sum())
            print(f"  -> Estimating joint-FE 20-bin + 1,000x block-bootstrap spline: {tier_name} | {ym} | {ant_regime} (focal N={n_foc:,}) ...")

            for bscheme, bcol in [("Quantile20", "bin20_quantile"), ("NominalPct20", "bin20_nominal")]:
                b_res = pooled_fe_bin_curve(
                    df_binned, ym, "c15_1d", bcol, "fe_st_season", "cluster_5deg",
                    focal_mask=fmask, min_cell_n=35, min_cells=4,
                )
                for r in b_res:
                    r.update({"tier": tier_name, "antecedent_regime": ant_regime, "bin_scheme": bscheme})
                    bin_rows.append(r)

            c_df, c_info = estimate_continuous_spline_and_bootstrap(
                df_binned, ym, "c15_1d", "fe_st_season", "cluster_5deg",
                direction=dir_exp,
                focal_mask=fmask,
                knots=(0.20, 0.52, 0.74, 0.88, 0.98),
                n_boot=1000,
                seed=SEED,
            )
            c_df["tier"] = tier_name
            c_df["antecedent_regime"] = ant_regime
            spline_dfs.append(c_df)

            c_info["tier"] = tier_name
            c_info["antecedent_regime"] = ant_regime
            crossover_rows.append(c_info)

    # ==========================================================================
    # PART B: PHYSICAL HYDROGEOLOGICAL MODERATORS UNDER DELUGE SPELLS (P >= P80)
    # ==========================================================================
    print("\n>>> [Part B] Testing physical hydrogeological moderators under Deluge spells (joint full-panel FE) ...")
    mod_rows: List[Dict[str, Any]] = []

    t1_mods = [
        ("cly_pc_sav_x", "Topsoil_Clay_Pct", False),
        ("snd_pc_sav_x", "Topsoil_Sand_Pct", False),
        ("slope_deg_x", "Topographic_Slope_Deg", False),
        ("kar_pct_x", "Karst_Fraction_Pct", False),
        ("ai_oudin", "Humidity_Index_P_over_PET", False),
        ("dor_pct_x", "Degree_of_Regulation_Pct", False),
        ("dor_pct_x", "Degree_of_Regulation_Log1p", True),
        ("gwt_cm_sav", "Atlas_WaterTable_Depth_cm", False),
    ]
    t2_mods = [
        ("clay_pct", "Topsoil_Clay_Pct", False),
        ("sand_pct", "Topsoil_Sand_Pct", False),
        ("slope_deg", "Topographic_Slope_Deg", False),
        ("kar_pct", "Karst_Fraction_Pct", False),
        ("ai_oudin", "Humidity_Index_P_over_PET", False),
        ("dor_pct", "Degree_of_Regulation_Pct", False),
        ("dor_pct", "Degree_of_Regulation_Log1p", True),
        ("mean_depth_m", "Borehole_Mean_WaterTable_Depth_m", False),
    ]

    for ant_regime, dmask_t1 in [
        ("All_Deluges_ge_P80", t1["fwd15_pct"] >= 0.80),
        ("Drought_Deluges_antP25_fwdP80", (t1["ant90_pct"] <= 0.25) & (t1["fwd15_pct"] >= 0.80)),
    ]:
        for ym in ["y_qlow_lag_eff", "y_qb_lag_eff", "y_qpeak_eff"]:
            for mcol, mlabel, mlog in t1_mods:
                res = test_physical_moderator_joint_fe(
                    t1, dmask_t1, ym, "c15_1d", mcol, mlabel, "fe_st_season", "cluster_5deg", log_transform=mlog
                )
                if res:
                    res.update({"tier": "Tier1_Caravan", "deluge_regime": ant_regime})
                    mod_rows.append(res)

    for ant_regime, dmask_t2 in [
        ("All_Deluges_ge_P80", t2["fwd15_pct"] >= 0.80),
        ("Drought_Deluges_antP25_fwdP80", (t2["ant90_pct"] <= 0.25) & (t2["fwd15_pct"] >= 0.80)),
    ]:
        for ym in ["y_dh_eff", "y_gw_fail"]:
            for mcol, mlabel, mlog in t2_mods:
                res = test_physical_moderator_joint_fe(
                    t2, dmask_t2, ym, "c15_1d", mcol, mlabel, "fe_st_season", "cluster_5deg", log_transform=mlog
                )
                if res:
                    res.update({"tier": "Tier2_USGS_GW", "deluge_regime": ant_regime})
                    mod_rows.append(res)

    # ==========================================================================
    # SAVE & VERIFY ZERO NaNs
    # ==========================================================================
    bin_df = pd.DataFrame(bin_rows)
    spline_df = pd.concat(spline_dfs, ignore_index=True)
    cross_df = pd.DataFrame(crossover_rows)
    mod_df = pd.DataFrame(mod_rows)

    for name, dfo in [("bin_df", bin_df), ("spline_df", spline_df), ("cross_df", cross_df), ("mod_df", mod_df)]:
        nan_cnt = int(dfo.isna().sum().sum())
        if nan_cnt > 0:
            raise ValueError(f"[AUDIT FAILURE] {name} contains {nan_cnt} NaNs:\n{dfo.isna().sum()}")

    f_bin = assert_safe_write(p2_dir / "phase2_20bin_phase_curve.csv")
    f_spl = assert_safe_write(p2_dir / "phase2_continuous_spline_curve.csv")
    f_crs = assert_safe_write(p2_dir / "phase2_crossover_thresholds_bootstrap.csv")
    f_mod = assert_safe_write(p2_dir / "phase2_physical_moderators_deluge.csv")

    bin_df.to_csv(f_bin, index=False)
    spline_df.to_csv(f_spl, index=False)
    cross_df.to_csv(f_crs, index=False)
    mod_df.to_csv(f_mod, index=False)

    print("\n" + "=" * 140)
    print("1. EXACT PHASE-TRANSITION CROSSOVER THRESHOLDS P* (1,000x 5-DEG SPATIAL BLOCK-BOOTSTRAP, JOINT FULL-PANEL FE)")
    print("=" * 140)
    cols_c = [
        "tier", "antecedent_regime", "y_metric", "n_focal_events", "n_clusters_5deg",
        "p_star_zero_crossing", "p_star_boot_ci95_lo", "p_star_boot_ci95_hi",
        "p_star_sig_95_onset", "median_p15_mm_at_pstar",
        "beta_at_P50", "beta_at_P88", "t_at_P88", "beta_at_P95", "t_at_P95", "t_delta_P95_minus_P50",
    ]
    print(cross_df[cols_c].to_string(index=False))

    print("\n" + "=" * 140)
    print("2. PHYSICAL HYDROGEOLOGICAL MODERATORS UNDER DELUGE SPELLS (fwd15_pct >= 0.80, JOINT FULL-PANEL FE)")
    print("=" * 140)
    cols_m = [
        "tier", "deluge_regime", "y_metric", "moderator_label", "n_deluge_events",
        "beta_c15_at_mean", "t_c15_at_mean", "beta_c15_x_1sd_mod", "t_c15_x_1sd_mod", "p_c15_x_1sd_mod",
        "beta_low_regime", "t_low_regime", "beta_high_regime", "t_high_regime",
    ]
    print(mod_df[cols_m].to_string(index=False))
    print("=" * 140)

    manifest = {
        "script": "src/03_phase2_continuous_threshold_and_modulators.py",
        "elapsed_sec": round(time.time() - t0, 2),
        "n_bootstrap": 1000,
        "zero_nan_verified": True,
        "outputs": {
            p.name: {
                "rows": int(len(df_o)),
                "nan_count": int(df_o.isna().sum().sum()),
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            }
            for p, df_o in [(f_bin, bin_df), (f_spl, spline_df), (f_crs, cross_df), (f_mod, mod_df)]
        },
    }
    f_man = assert_safe_write(p2_dir / "phase2_script03_manifest.json")
    f_man.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[COMPLETED] Script 03 in {time.time() - t0:.1f}s | Zero NaNs verified | Manifest: {f_man}")


if __name__ == "__main__":
    main()
