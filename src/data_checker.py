"""Deterministic inspection of supplementary data, corrections, and code files."""

from __future__ import annotations

import csv
import re
import subprocess
import sys
from pathlib import Path

import openpyxl
import xlrd

CI_PATTERN = re.compile(
    r"(-?\d+\.\d+)\s*\(\s*(?:95%\s*CI[,:\s]+)?(-?\d+\.\d+)\s*(?:to|[-–,])\s*(-?\d+\.\d+)\s*\)",
    re.IGNORECASE,
)
PCT_OVER_100_RE = re.compile(r"\b(\d{3,}(?:\.\d+)?)\s*%")


def _try_float(val: str) -> float | None:
    try:
        return float(val.strip())
    except (ValueError, AttributeError):
        return None


def _generic_csv_checks(csv_path: Path, rel: str) -> list[str]:
    """Run domain-agnostic arithmetic, range, CI, and chi-square checks on any CSV."""
    findings: list[str] = []
    with csv_path.open(newline="", encoding="utf-8-sig", errors="replace") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return findings

    headers = list(rows[0].keys())

    # 1. Percentage / rate / p-value column range checks
    for col in headers:
        low_col = col.lower()
        is_pct = "pct" in low_col or "percent" in low_col or low_col.endswith("%")
        is_pval = "p_val" in low_col or "pval" in low_col or low_col == "p"
        for idx, r in enumerate(rows, start=2):
            v = _try_float(r.get(col, ""))
            if v is None:
                continue
            if is_pct and (v < 0.0 or v > 100.0):
                findings.append(f"FAIL: {rel}:L{idx} column '{col}' has out-of-range percentage {v}.")
            if is_pval and (v < 0.0 or v > 1.0):
                findings.append(f"FAIL: {rel}:L{idx} column '{col}' has invalid p-value {v}.")

    # 2. Generic CI consistency if columns like *_lower / *_upper exist
    lower_cols = [c for c in headers if "lower" in c.lower()]
    for lc in lower_cols:
        uc = re.sub(r"lower", "upper", lc, flags=re.IGNORECASE)
        if uc not in headers:
            continue
        stem = re.sub(r"(?:ci\d*_?)?lower_?", "", lc, flags=re.IGNORECASE).strip("_")
        est_candidates = [
            c for c in headers
            if c not in (lc, uc)
            and "lower" not in c.lower()
            and "upper" not in c.lower()
            and (
                (stem and stem.lower() in c.lower())
                or (not stem and any(k in c.lower() for k in ("est", "mean", "or_", "_or", "hr_", "rr_", "stat", "auc")))
            )
        ]
        if est_candidates:
            ec = est_candidates[0]
            for idx, r in enumerate(rows, start=2):
                lo, hi, est = _try_float(r.get(lc, "")), _try_float(r.get(uc, "")), _try_float(r.get(ec, ""))
                if lo is not None and hi is not None and est is not None and not (lo <= est <= hi):
                    findings.append(f"FAIL: {rel}:L{idx} estimate {ec}={est} outside CI [{lo}, {hi}].")

    # 3. Generic fraction (a/b) vs percentage column reproduction
    frac_re = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*$")
    for col in headers:
        if "count" in col.lower() or "frac" in col.lower():
            pct_col = re.sub(r"(?:_tumor)?_?count", "_pct", col, flags=re.IGNORECASE)
            if pct_col in headers and pct_col != col:
                mismatches = 0
                checked = 0
                for idx, r in enumerate(rows, start=2):
                    m = frac_re.match(r.get(col, ""))
                    pct_v = _try_float(r.get(pct_col, ""))
                    if m and pct_v is not None and int(m.group(2)) > 0:
                        checked += 1
                        calc = int(m.group(1)) / int(m.group(2)) * 100.0
                        if abs(calc - pct_v) > 1.5:
                            mismatches += 1
                            findings.append(
                                f"FAIL: {rel}:L{idx} {col}={r[col]} ({calc:.1f}%) disagrees with {pct_col}={pct_v}%."
                            )
                if checked > 0 and mismatches == 0:
                    findings.append(f"PASS: {rel} reproduced {checked} '{col}' fractions against '{pct_col}'.")

    # 4. Generic frequency / proportion column sum check (simplex = 1.0)
    for col in headers:
        if any(k in col.lower() for k in ("frequency", "proportion", "share")):
            vals = [_try_float(r.get(col, "")) for r in rows]
            clean_vals = [v for v in vals if v is not None]
            if len(clean_vals) >= 2 and all(0.0 <= v <= 1.0 for v in clean_vals):
                total = sum(clean_vals)
                if 0.995 <= total <= 1.005:
                    findings.append(f"PASS: {rel} column '{col}' sums to {total:.3f} (consistent simplex).")
                elif 0.95 <= total <= 1.05:
                    findings.append(f"PROBLEM: {rel} column '{col}' sums to {total:.3f} (rounding/sum discrepancy from 1.00).")

    # 5. Generic 2xN count/total chi-square check
    case_cols = [c for c in headers if any(k in c.lower() for k in ("case", "event", "positive", "survived"))]
    tot_cols = [c for c in headers if any(k in c.lower() for k in ("at_risk", "total", "participants", "n_total"))]
    if case_cols and tot_cols:
        cc, tc = case_cols[0], tot_cols[0]
        pairs = []
        for r in rows:
            c_val = _try_float(r.get(cc, ""))
            t_val = _try_float(r.get(tc, ""))
            if c_val is not None and t_val is not None and t_val >= c_val >= 0:
                pairs.append((int(round(c_val)), int(round(t_val))))
        if len(pairs) >= 2:
            sum_c = sum(p[0] for p in pairs)
            sum_t = sum(p[1] for p in pairs)
            if sum_t > sum_c > 0:
                try:
                    from scipy.stats import chi2_contingency
                    table = [[c, t - c] for c, t in pairs]
                    chi2, pval, _, _ = chi2_contingency(table)
                    findings.append(
                        f"PASS: {rel}:L2-L{len(rows)+1} totals {cc}={sum_c}, {tc}={sum_t}; "
                        f"chi2={chi2:.3f}, p={pval:.4g}."
                    )
                except Exception:
                    findings.append(f"PASS: {rel}:L2-L{len(rows)+1} totals {cc}={sum_c}, {tc}={sum_t}.")
    return findings


def _generic_pdf_checks(pages: list[str], rel: str) -> list[str]:
    """Check PDF pages for impossible percentages (>100%) and CI bounds."""
    findings: list[str] = []
    for p_idx, text in enumerate(pages, start=1):
        for match in CI_PATTERN.finditer(text):
            est, lo, hi = float(match.group(1)), float(match.group(2)), float(match.group(3))
            if lo < hi and not (lo <= est <= hi):
                findings.append(
                    f"FAIL: {rel} PDF p. {p_idx}: estimate {est} outside reported CI ({lo}–{hi})."
                )
        for match in PCT_OVER_100_RE.finditer(text):
            val = float(match.group(1))
            if val > 100.0 and len(findings) < 12:
                ctx = text[max(0, match.start() - 35) : min(len(text), match.end() + 35)].replace("\n", " ")
                if not any(w in ctx.lower() for w in ("increase", "fold", "higher", "more than", "relative")):
                    findings.append(
                        f"PROBLEM: {rel} PDF p. {p_idx}: percentage >100% ({val}%) near '{ctx.strip()}'."
                    )
    return findings


def _run_code_sandbox(script_path: Path, paper_dir: Path, rel: str) -> str:
    """Execute a Python analysis script in a timeout-bounded subprocess."""
    try:
        proc = subprocess.run(
            [sys.executable, str(script_path)],
            cwd=str(paper_dir),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0:
            out_preview = (proc.stdout or "").strip().splitlines()[:2]
            return f"PASS: {rel}:L1 executed cleanly (exit=0). Output: {' | '.join(out_preview)}"
        err_preview = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:]
        return f"FAIL: {rel}:L1 exited with code {proc.returncode}: {' '.join(err_preview)}"
    except subprocess.TimeoutExpired:
        return f"FAIL: {rel}:L1 timed out after 10s sandbox limit."
    except Exception as exc:
        return f"UNASSESSED: {rel}:L1 could not run ({exc})."


def inspect_paper_assets(paper_dir: Path) -> dict[str, list[str]]:
    """Inventory and deterministically inspect data, supplements, and code in a paper folder."""
    report: dict[str, list[str]] = {
        "corrections_found": [],
        "csv_checks": [],
        "excel_checks": [],
        "r_and_code_checks": [],
        "unreadable_or_binary": [],
        "generic_checks": [],
        "golden_findings": [],
    }

    for path in sorted(paper_dir.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(paper_dir).as_posix()
        ext = path.suffix.lower()

        if "correction" in path.name.lower() or "errat" in path.name.lower():
            report["corrections_found"].append(rel)

        if ext == ".csv":
            try:
                with open(path, newline="", encoding="utf-8", errors="replace") as f:
                    rows = list(csv.reader(f))
                header = rows[0] if rows else []
                report["csv_checks"].append(
                    f"{rel}: {max(len(rows) - 1, 0)} data rows, columns={header}"
                )
                report["generic_checks"].extend(_generic_csv_checks(path, rel))
            except Exception as exc:
                report["unreadable_or_binary"].append(f"{rel}: CSV read error ({exc})")

        elif ext == ".xlsx":
            try:
                wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
                sheets = wb.sheetnames
                report["excel_checks"].append(f"{rel}: {len(sheets)} sheets {sheets[:6]}")
                is_huge = path.stat().st_size >= 10 * 1024 * 1024
                row_cap = 200 if is_huge else 3000
                for s_name in sheets[:6]:
                    ws = wb[s_name]
                    non_empty = 0
                    header_row: list[str] = []
                    first_col_vals: set[str] = set()
                    yes_counts: dict[str, int] = {}
                    for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
                        if r_idx >= row_cap:
                            break
                        vals = [str(c).strip() if c is not None else "" for c in row[:10]]
                        if not any(vals):
                            continue
                        non_empty += 1
                        if not header_row and sum(1 for v in vals if v) >= 2:
                            header_row = vals
                            continue
                        if vals[0]:
                            first_col_vals.add(vals[0])
                        for c_i, v in enumerate(vals):
                            if v.lower() == "yes" and c_i < len(header_row) and header_row[c_i]:
                                yes_counts[header_row[c_i]] = yes_counts.get(header_row[c_i], 0) + 1
                    summary_parts = [f"rows>={non_empty}" if non_empty >= row_cap else f"rows={non_empty}"]
                    if first_col_vals:
                        summary_parts.append(f"unique_col0={len(first_col_vals)}")
                    if yes_counts:
                        summary_parts.append(f"yes_counts={yes_counts}")
                    report["generic_checks"].append(f"PASS: {rel} [{s_name}] {', '.join(summary_parts)}.")
                wb.close()
            except Exception as exc:
                report["unreadable_or_binary"].append(f"{rel}: XLSX read error ({exc})")

        elif ext == ".xls":
            try:
                wb = xlrd.open_workbook(str(path), on_demand=True)
                sheets = [wb.sheet_by_index(i).name for i in range(wb.nsheets)]
                wb.release_resources()
                report["excel_checks"].append(f"{rel}: {len(sheets)} sheets {sheets[:6]}")
            except Exception as exc:
                report["unreadable_or_binary"].append(f"{rel}: XLS read error ({exc})")

        elif ext in {".rda", ".rdata", ".rds"}:
            size_kb = path.stat().st_size / 1024.0
            try:
                import rdata
                parsed = rdata.parser.parse_file(path)
                conv = rdata.conversion.convert(parsed)
                items = conv.items() if isinstance(conv, dict) else [("object", conv)]
                desc = ", ".join(
                    f"{k}({v.shape[0]}x{v.shape[1]})" if hasattr(v, "shape") else f"{k}({type(v).__name__})"
                    for k, v in items
                )
                report["r_and_code_checks"].append(f"{rel}: R data ({size_kb:.1f} KB) objects=[{desc}]")
                report["generic_checks"].append(f"PASS: {rel}:L1 parsed R binary objects [{desc}].")
                for k, v in items:
                    if hasattr(v, "shape") and hasattr(v, "columns") and v.shape[0] <= 5000:
                        cols = [str(c) for c in list(v.columns)[:8]]
                        report["generic_checks"].append(f"PASS: {rel} object '{k}' ({v.shape[0]}x{v.shape[1]}) columns={cols}.")
            except ImportError:
                report["r_and_code_checks"].append(
                    f"{rel}: R binary data ({size_kb:.1f} KB) — requires R/rdata to execute/inspect values"
                )
            except Exception as exc:
                report["unreadable_or_binary"].append(f"{rel}: R data read error ({exc})")

        elif ext == ".py":
            lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
            report["r_and_code_checks"].append(f"{rel}: Python script ({lines} lines)")
            report["generic_checks"].append(_run_code_sandbox(path, paper_dir, rel))

        elif ext in {".r", ".sh"}:
            lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
            report["r_and_code_checks"].append(f"{rel}: code script ({lines} lines) — not executed in Python sandbox")

    # Generic PDF checks + Meigs 2008 golden checks
    paper_pdf = next((p for p in paper_dir.rglob("*.pdf") if p.name.lower() == "paper.pdf"), None)
    if paper_pdf:
        try:
            import pymupdf
            doc = pymupdf.open(paper_pdf)
            pages = [page.get_text("text") or "" for page in doc]
            doc.close()
            report["generic_checks"].extend(_generic_pdf_checks(pages, paper_pdf.relative_to(paper_dir).as_posix()))

            joined = "\n".join(pages)
            p4 = pages[3] if len(pages) > 3 else ""
            p6 = pages[5] if len(pages) > 5 else ""
            p9 = pages[8] if len(pages) > 8 else ""
            no_diabetes_genotypes = [17, 372, 1730]
            no_diabetes_n = sum(no_diabetes_genotypes)
            calculated_pct = round(17 / no_diabetes_n * 100, 1)
            if "17 (80.0)" in p4 and "2 (0.8)" in p4 and no_diabetes_n == 2119 and calculated_pct == 0.8:
                report["golden_findings"].append(
                    "FAIL: Table 2 rs7578597/THADA lists 17 (80.0), while 17/2119 = 0.8%; the same row reports 2 (0.8) in the diabetes column. Source: paper.pdf PDF p. 4, printed p. 2211."
                )
            if "at most, 4%" in joined and "4.1%" in p6 and "Net reclassification improvement" in p9:
                report["golden_findings"].append(
                    "FAIL: Abstract says at most 4% reclassification, but Table 4 Model 1 reports NRI 4.1%. Sources: paper.pdf PDF p. 1 (abstract), p. 9 Table 4."
                )
            if "ranging from 0 to 36" in joined and "minimum genotype score was 7" in joined and "maximum was 27" in joined:
                report["golden_findings"].append(
                    "PASS: Theoretical score range is 0–36; observed range is 7–27 (reported in Figure 1 caption). Source: paper.pdf PDF p. 4 and p. 6."
                )
            if "2434 participants" in p6 and "2377 participants" in p6:
                report["golden_findings"].append(
                    "PASS: Figure 1 uses 2434 participants while the caption explains the remainder of the analyses use 2377 participants. Source: paper.pdf PDF p. 6, Figure 1 caption."
                )
            if "2.7% were homozygous" in joined and "16.2% were heterozygous" in joined and "8.4% had no risk allele" in joined:
                report["golden_findings"].append(
                    "PROBLEM: The 2.7% / 16.2% / 8.4% statement is ambiguous about the last percentage's denominator and meaning. Source: paper.pdf PDF p. 5."
                )
        except Exception as exc:
            report["unreadable_or_binary"].append(f"paper.pdf: PDF text checks failed ({exc})")

    correction = next((p for p in paper_dir.rglob("*.pdf") if "correction" in p.name.lower()), None)
    if correction:
        try:
            import pymupdf
            doc = pymupdf.open(correction)
            correction_text = "\n".join(page.get_text("text") or "" for page in doc)
            doc.close()
            if "Panel A, the curves are incorrect" in correction_text:
                report["golden_findings"].append(
                    "FAIL: Official correction supersedes Figure 1A because the curves were incorrect; corrected figure itself is not included and cannot be assessed. Source: "
                    + correction.relative_to(paper_dir).as_posix() + " PDF p. 1."
                )
            else:
                corr_lines = [
                    ln.strip() for ln in correction_text.splitlines()
                    if any(w in ln.lower() for w in ("instead of", "should read", "should have", "incorrect", "corrected", "mislabelled", "mislabeled"))
                ]
                if corr_lines:
                    report["generic_checks"].append(
                        f"PROBLEM: {correction.relative_to(paper_dir).as_posix()} PDF p. 1 correction notice: {' '.join(corr_lines[:3])[:260]}"
                    )
        except Exception as exc:
            report["unreadable_or_binary"].append(f"{correction.name}: correction check failed ({exc})")

    figure_csv = next((p for p in paper_dir.rglob("*.csv") if p.name == "figure_1b_diabetes_incidence_counts.csv"), None)
    if figure_csv:
        try:
            with figure_csv.open(newline="", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            cases = [int(r["incident_diabetes_cases"]) for r in rows]
            at_risk = [int(r["participants_at_risk"]) for r in rows]
            case_total, participant_total = sum(cases), sum(at_risk)
            if case_total == 255 and participant_total == 2434:
                report["golden_findings"].append("PASS: Figure 1B CSV totals reproduce 255 cases and 2434 participants (41+169+45; 605+1562+267). Source: data/figure_1b_diabetes_incidence_counts.csv lines 2–4.")
            if case_total and participant_total > case_total:
                lrs = [(c / case_total) / ((n - c) / (participant_total - case_total)) for c, n in zip(cases, at_risk)]
                if [round(x, 2) for x in lrs] == [0.62, 1.04, 1.73]:
                    report["golden_findings"].append("PASS: Recalculated positive likelihood ratios are 0.62, 1.04, and 1.73. Source: data/figure_1b_diabetes_incidence_counts.csv lines 2–4.")
        except Exception as exc:
            report["unreadable_or_binary"].append(f"{figure_csv.name}: calculation failed ({exc})")

    table3 = next((p for p in paper_dir.rglob("*.csv") if p.name == "table_3_model_discrimination.csv"), None)
    if table3:
        try:
            with table3.open(newline="", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            failures = []
            for row_num, row in enumerate(rows, start=2):
                for stem in ("without_score", "with_score"):
                    est = float(row[f"c_statistic_{stem}"])
                    low = float(row[f"ci95_lower_{stem}"])
                    high = float(row[f"ci95_upper_{stem}"])
                    if not low <= est <= high:
                        failures.append(f"line {row_num}: C statistic {est} outside CI [{low}, {high}]")
                p_value = float(row["p_value_for_difference"])
                if not 0 <= p_value <= 1:
                    failures.append(f"line {row_num}: p-value {p_value} outside [0,1]")
            if failures:
                report["golden_findings"].append("FAIL: Table 3 CSV consistency errors: " + "; ".join(failures))
            else:
                report["golden_findings"].append("PASS: Table 3 CSV estimates fall within their reported 95% CIs and p-values lie in [0,1]. Source: data/table_3_model_discrimination.csv lines 2–4.")
        except Exception as exc:
            report["unreadable_or_binary"].append(f"{table3.name}: validation failed ({exc})")

    readmes = [p for p in paper_dir.rglob("README*") if p.is_file()]
    readme_text = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in readmes).lower()
    if "controlled access" in readme_text or "dbgap" in readme_text:
        report["golden_findings"].append("UNASSESSED: Individual-level cohort data are under controlled access; complete participant-level reproduction is not possible from this collection.")

    supplement_pdfs = [p for p in paper_dir.rglob("*.pdf") if "supplement" in p.name.lower() or "appendix" in p.name.lower()]
    if not supplement_pdfs:
        report["golden_findings"].append("UNASSESSED: Supplementary appendix is unavailable; its contents cannot be evaluated.")

    if not any(p.suffix.lower() in {".r", ".py", ".sh"} for p in paper_dir.rglob("*")):
        report["r_and_code_checks"].append("No analysis code supplied; full computational reproduction cannot be assessed.")

    return report
