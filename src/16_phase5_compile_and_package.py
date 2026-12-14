#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 5 — Script 16: Compile LaTeX PDFs and Assemble Nature Climate Change Submission Package
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : ZERO access.
  3. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from typing import List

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


def get_tex_env() -> dict:
    env = os.environ.copy()
    local_bin = "/home/hong1233718/.local/bin"
    if local_bin not in env.get("PATH", ""):
        env["PATH"] = f"{local_bin}:{env.get('PATH', '')}"
    return env


def run_cmd(cmd: List[str], cwd: Path, env: dict, label: str) -> str:
    assert_safe_write(cwd)
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    if proc.returncode != 0:
        tail = "\n".join(proc.stdout.splitlines()[-45:])
        raise RuntimeError(f"[{label}] Command failed (exit {proc.returncode}): {' '.join(cmd)}\n{tail}")
    return proc.stdout


def compile_latex_document(stem: str, manuscript_dir: Path, use_bibtex: bool = True) -> Path:
    env = get_tex_env()
    pdflatex_bin = shutil.which("pdflatex", path=env["PATH"])
    bibtex_bin = shutil.which("bibtex", path=env["PATH"])
    if not pdflatex_bin:
        raise FileNotFoundError("pdflatex binary not found in PATH!")
    if use_bibtex and not bibtex_bin:
        raise FileNotFoundError("bibtex binary not found in PATH!")

    tex_file = manuscript_dir / f"{stem}.tex"
    if not tex_file.exists():
        raise FileNotFoundError(f"Missing TeX source: {tex_file}")

    print(f"    [Compile] {stem}.tex -> Pass 1 (pdflatex)...")
    run_cmd([pdflatex_bin, "-interaction=nonstopmode", "-halt-on-error", f"{stem}.tex"], manuscript_dir, env, f"{stem}:pdflatex1")

    if use_bibtex:
        aux_txt = (manuscript_dir / f"{stem}.aux").read_text(encoding="utf-8", errors="ignore")
        if "\\citation" in aux_txt:
            print(f"    [Compile] {stem}.aux -> BibTeX...")
            bib_out = run_cmd([bibtex_bin, stem], manuscript_dir, env, f"{stem}:bibtex")
            if "error message" in bib_out.lower():
                raise RuntimeError(f"[{stem}:bibtex] BibTeX reported error:\n{bib_out}")

    print(f"    [Compile] {stem}.tex -> Pass 2 (pdflatex)...")
    run_cmd([pdflatex_bin, "-interaction=nonstopmode", "-halt-on-error", f"{stem}.tex"], manuscript_dir, env, f"{stem}:pdflatex2")

    print(f"    [Compile] {stem}.tex -> Pass 3 (pdflatex)...")
    run_cmd([pdflatex_bin, "-interaction=nonstopmode", "-halt-on-error", f"{stem}.tex"], manuscript_dir, env, f"{stem}:pdflatex3")

    log_path = manuscript_dir / f"{stem}.log"
    log_txt = log_path.read_text(encoding="utf-8", errors="ignore")
    undef_warnings = [
        ln for ln in log_txt.splitlines()
        if ("LaTeX Warning: Reference" in ln and "undefined" in ln)
        or ("LaTeX Warning: Citation" in ln and "undefined" in ln)
        or ("LaTeX Warning: There were undefined references" in ln)
    ]
    if undef_warnings:
        raise RuntimeError(f"[{stem}] Undefined citations or cross-references detected:\n" + "\n".join(undef_warnings))

    pdf_path = manuscript_dir / f"{stem}.pdf"
    if not pdf_path.exists() or pdf_path.stat().st_size < 10_000:
        raise RuntimeError(f"[{stem}] Compiled PDF missing or suspiciously small: {pdf_path}")

    return pdf_path


def build_submission_package(manuscript_dir: Path) -> Path:
    pkg_dir = assert_safe_write(WORKSPACE_ROOT / "submission_package_ncc")
    if pkg_dir.exists():
        shutil.rmtree(pkg_dir)
    pkg_dir.mkdir(parents=True, exist_ok=True)

    # 1. Copy standalone compiled PDFs
    for stem in ["Main_Manuscript_NCC", "Supplementary_Information_NCC", "Cover_Letter_NCC"]:
        src_pdf = manuscript_dir / f"{stem}.pdf"
        dst_pdf = assert_safe_write(pkg_dir / f"{stem}.pdf")
        shutil.copy2(src_pdf, dst_pdf)

    # 2. Copy Nature Source_Data.xlsx
    src_xlsx = WORKSPACE_ROOT / "outputs" / "phase4" / "Source_Data.xlsx"
    if not src_xlsx.exists():
        raise FileNotFoundError(f"Missing Source_Data.xlsx at {src_xlsx}")
    shutil.copy2(src_xlsx, assert_safe_write(pkg_dir / "Source_Data.xlsx"))

    # 3. Copy individual high-resolution vector Main Figures (Fig1.pdf .. Fig5.pdf) & Extended Data Figures (ED_Fig1.pdf .. ED_Fig8.pdf) & Supplementary Figures
    main_fig_map = {
        "Fig1.pdf": WORKSPACE_ROOT / "outputs/figures/main/Fig1_Observational_Network_and_Phase_Transition.pdf",
        "Fig2.pdf": WORKSPACE_ROOT / "outputs/figures/main/Fig2_Modulators_Reservoirs_GRACE_and_Showcase.pdf",
        "Fig3.pdf": WORKSPACE_ROOT / "outputs/figures/main/Fig3_Historical_Observational_Trends_1980_2024.pdf",
        "Fig4.pdf": WORKSPACE_ROOT / "outputs/figures/main/Fig4_CMIP6_Dual_Structural_Biases.pdf",
        "Fig5.pdf": WORKSPACE_ROOT / "outputs/figures/main/Fig5_Constrained_Projections_Phantom_Recharge_Exposure.pdf",
    }
    pkg_main_figs = assert_safe_write(pkg_dir / "figures" / "main")
    pkg_main_figs.mkdir(parents=True, exist_ok=True)
    for short_name, src_fig in main_fig_map.items():
        if not src_fig.exists():
            raise FileNotFoundError(f"Missing main figure PDF: {src_fig}")
        shutil.copy2(src_fig, assert_safe_write(pkg_main_figs / short_name))

    ed_src_dir = WORKSPACE_ROOT / "outputs" / "figures" / "extended_data"
    pkg_ed_figs = assert_safe_write(pkg_dir / "figures" / "extended_data")
    pkg_ed_figs.mkdir(parents=True, exist_ok=True)
    ed_pdfs = sorted(ed_src_dir.glob("ED_Fig*.pdf"))
    assert len(ed_pdfs) == 8, f"Expected 8 ED figure PDFs, found {len(ed_pdfs)}"
    for p in ed_pdfs:
        m = re.match(r"^(ED_Fig\d+)_", p.name)
        short_ed = f"{m.group(1)}.pdf" if m else p.name
        shutil.copy2(p, assert_safe_write(pkg_ed_figs / short_ed))

    supp_src_dir = WORKSPACE_ROOT / "outputs" / "figures" / "supplementary"
    pkg_supp_figs = assert_safe_write(pkg_dir / "figures" / "supplementary")
    pkg_supp_figs.mkdir(parents=True, exist_ok=True)
    supp_pdfs = sorted(supp_src_dir.glob("Supp_Fig*.pdf"), key=lambda x: int(re.search(r"Supp_Fig(\d+)_", x.name).group(1)))
    assert len(supp_pdfs) == 10, f"Expected 10 Supp figure PDFs, found {len(supp_pdfs)}"
    for p in supp_pdfs:
        m = re.match(r"^(Supp_Fig\d+)_", p.name)
        short_supp = f"{m.group(1)}.pdf" if m else p.name
        shutil.copy2(p, assert_safe_write(pkg_supp_figs / short_supp))

    # 4. Build 100% self-contained overleaf_latex_source.zip
    zip_path = assert_safe_write(pkg_dir / "overleaf_latex_source.zip")
    rewritten_tex_map = {}
    for stem in ["Main_Manuscript_NCC", "Supplementary_Information_NCC", "Cover_Letter_NCC"]:
        raw_tex = (manuscript_dir / f"{stem}.tex").read_text(encoding="utf-8")
        # Rewrite relative figure paths ../outputs/figures/ -> figures/ so Overleaf compiles out-of-the-box
        clean_tex = raw_tex.replace("../outputs/figures/", "figures/")
        rewritten_tex_map[f"{stem}.tex"] = clean_tex

    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, content in rewritten_tex_map.items():
            zf.writestr(arcname, content)
        zf.write(manuscript_dir / "references.bib", arcname="references.bib")
        # Include compiled .bbl files as well for journals/systems that compile without running BibTeX
        for stem in ["Main_Manuscript_NCC", "Supplementary_Information_NCC"]:
            bbl = manuscript_dir / f"{stem}.bbl"
            if bbl.exists():
                zf.write(bbl, arcname=f"{stem}.bbl")
        # Include all booktabs tables
        for tbl in sorted((manuscript_dir / "tables").glob("*.tex")):
            zf.write(tbl, arcname=f"tables/{tbl.name}")
        # Include all referenced vector figures under figures/{main,extended_data,supplementary}/
        for sub in ["main", "extended_data", "supplementary"]:
            for fig_pdf in sorted((WORKSPACE_ROOT / "outputs" / "figures" / sub).glob("*.pdf")):
                zf.write(fig_pdf, arcname=f"figures/{sub}/{fig_pdf.name}")

    # Verify every \includegraphics and \input in zipped TeX files resolves inside the zip!
    with zipfile.ZipFile(zip_path, mode="r") as zf:
        names = set(zf.namelist())
        for tex_name in ["Main_Manuscript_NCC.tex", "Supplementary_Information_NCC.tex", "Cover_Letter_NCC.tex"]:
            txt = zf.read(tex_name).decode("utf-8")
            for inc in re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", txt):
                if inc not in names:
                    raise RuntimeError(f"[Overleaf Zip Defect] Missing figure '{inc}' referenced by {tex_name}")
            for inp in re.findall(r"\\input\{([^}]+)\}", txt):
                target = inp if inp.endswith(".tex") else f"{inp}.tex"
                if target not in names:
                    raise RuntimeError(f"[Overleaf Zip Defect] Missing table '{target}' referenced by {tex_name}")

    return pkg_dir


def main() -> None:
    t0 = time.time()
    manuscript_dir = assert_safe_write(WORKSPACE_ROOT / "manuscript")

    p_main = compile_latex_document("Main_Manuscript_NCC", manuscript_dir, use_bibtex=True)
    p_si = compile_latex_document("Supplementary_Information_NCC", manuscript_dir, use_bibtex=True)
    p_cov = compile_latex_document("Cover_Letter_NCC", manuscript_dir, use_bibtex=False)

    pkg_dir = build_submission_package(manuscript_dir)

    print(f">>> [Phase 5 - Script 16] SUCCESS in {time.time() - t0:.2f}s!")
    print(f"    - Main Manuscript PDF : {p_main} ({p_main.stat().st_size / 1e6:.2f} MB)")
    print(f"    - Supp. Info PDF      : {p_si} ({p_si.stat().st_size / 1e6:.2f} MB)")
    print(f"    - Cover Letter PDF    : {p_cov} ({p_cov.stat().st_size / 1e6:.2f} MB)")
    print(f"    - Submission Bundle   : {pkg_dir}")


if __name__ == "__main__":
    main()
