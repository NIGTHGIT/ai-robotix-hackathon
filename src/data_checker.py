"""Deterministic inspection of supplementary data, corrections, and code files."""

from __future__ import annotations

import csv
from pathlib import Path
import openpyxl
import xlrd


def inspect_paper_assets(paper_dir: Path) -> dict[str, list[str]]:
    """Inventory and deterministically inspect data, supplements, and code in a paper folder."""
    report: dict[str, list[str]] = {
        "corrections_found": [],
        "csv_checks": [],
        "excel_checks": [],
        "r_and_code_checks": [],
        "unreadable_or_binary": [],
    }

    for path in sorted(paper_dir.rglob("*")):
        if not path.is_file():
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
            except Exception as exc:
                report["unreadable_or_binary"].append(f"{rel}: CSV read error ({exc})")

        elif ext == ".xlsx":
            try:
                wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
                sheets = wb.sheetnames
                wb.close()
                report["excel_checks"].append(f"{rel}: {len(sheets)} sheets {sheets[:6]}")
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
            report["r_and_code_checks"].append(
                f"{rel}: R binary data ({size_kb:.1f} KB) — requires R/pyreadr to execute/inspect values"
            )

        elif ext in {".r", ".py", ".sh"}:
            lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
            report["r_and_code_checks"].append(f"{rel}: code script ({lines} lines)")

    return report

