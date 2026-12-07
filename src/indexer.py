"""Provenance-preserving indexer for scientific papers, supplements, data, and code."""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Iterable

import pymupdf
import openpyxl
import xlrd

from models import EvidenceChunk

SECTION_RE = re.compile(
    r"^(?:\d+\.?\s+)?"
    r"(abstract|introduction|background|methods|materials and methods|"
    r"results|discussion|conclusions?|references|acknowledg(?:e)?ments|"
    r"author correction|correction|supplementary)\b",
    re.IGNORECASE,
)

TEXT_EXTS = {".md", ".txt", ".rd", ".r", ".py", ".sh", ".json", ".yaml", ".yml"}
TEXT_NAMES = {"DESCRIPTION", "LICENSE", "README"}


def _detect_section(text: str, current_section: str) -> str:
    """Detect the latest section heading in a page's lines."""
    for line in text.splitlines():
        stripped = line.strip()
        if 3 <= len(stripped) <= 80:
            match = SECTION_RE.match(stripped)
            if match:
                return match.group(1).title()
    return current_section


def _chunk_text(text: str, max_chars: int = 1800, overlap: int = 250) -> list[tuple[int, int, str]]:
    """Split text into overlapping character spans (char_start, char_end, slice)."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [(0, len(cleaned), cleaned)]

    spans: list[tuple[int, int, str]] = []
    start = 0
    n = len(cleaned)
    while start < n:
        end = min(start + max_chars, n)
        if end < n:
            split_at = cleaned.rfind("\n", start + max_chars // 2, end)
            if split_at == -1:
                split_at = cleaned.rfind(" ", start + max_chars // 2, end)
            if split_at > start:
                end = split_at
        chunk = cleaned[start:end].strip()
        if chunk:
            spans.append((start, end, chunk))
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return spans


def index_pdf(paper_id: str, pdf_path: Path, rel_path: str) -> list[EvidenceChunk]:
    """Index a PDF page-by-page preserving page numbers, sections, and character spans."""
    chunks: list[EvidenceChunk] = []
    current_section = "Front Matter"
    doc = pymupdf.open(pdf_path)
    try:
        for page_idx in range(len(doc)):
            page_num = page_idx + 1
            page_text = doc[page_idx].get_text("text") or ""
            if not page_text.strip():
                try:
                    import pytesseract
                    from PIL import Image
                    pix = doc[page_idx].get_pixmap(dpi=240)
                    page_text = pytesseract.image_to_string(Image.open(io.BytesIO(pix.tobytes("png"))))
                except Exception:
                    page_text = ""
            printed_match = re.search(r"(?m)^\s*(\d{3,4}(?:-[a-z])?)\s*$", page_text, re.IGNORECASE)
            if not printed_match:
                printed_match = re.search(r"(?i)N Engl J Med\s+\d{4};\d+:([0-9]{3,4}-[a-z])", page_text)
            printed_page = printed_match.group(1) if printed_match else None
            current_section = _detect_section(page_text, current_section)
            for c_idx, (c_start, c_end, slice_text) in enumerate(_chunk_text(page_text)):
                chunks.append(
                    EvidenceChunk(
                        chunk_id=f"{paper_id}::{rel_path}::p{page_num}::c{c_idx}",
                        paper_id=paper_id,
                        source_file=rel_path,
                        source_type="pdf",
                        page=page_num,
                        printed_page=printed_page,
                        section=current_section,
                        char_start=c_start,
                        char_end=c_end,
                        text=slice_text,
                    )
                )
    finally:
        doc.close()
    return chunks


def index_csv_or_text(
    paper_id: str,
    file_path: Path,
    rel_path: str,
    source_type: str,
    lines_per_chunk: int = 40,
) -> list[EvidenceChunk]:
    """Index a CSV, R doc, code, or text file with exact 1-based line ranges."""
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    lines = raw.splitlines()
    if not lines:
        return []

    chunks: list[EvidenceChunk] = []
    for idx, start in enumerate(range(0, len(lines), lines_per_chunk)):
        batch = lines[start : start + lines_per_chunk]
        text = "\n".join(batch).strip()
        if not text:
            continue
        l_start = start + 1
        l_end = start + len(batch)
        chunks.append(
            EvidenceChunk(
                chunk_id=f"{paper_id}::{rel_path}::L{l_start}-{l_end}",
                paper_id=paper_id,
                source_file=rel_path,
                source_type=source_type,  # type: ignore[arg-type]
                section=file_path.name,
                line_start=l_start,
                line_end=l_end,
                text=text,
            )
        )
    return chunks


def index_excel(
    paper_id: str,
    excel_path: Path,
    rel_path: str,
    max_rows_per_sheet: int = 30,
) -> list[EvidenceChunk]:
    """Index Excel (.xlsx/.xls) sheet names, dimensions, and header/sample rows safely."""
    chunks: list[EvidenceChunk] = []
    suffix = excel_path.suffix.lower()

    if suffix == ".xlsx":
        wb = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)
        try:
            for s_idx, sheet_name in enumerate(wb.sheetnames):
                ws = wb[sheet_name]
                rows_preview: list[str] = []
                row_count = 0
                for row in ws.iter_rows(values_only=True):
                    row_count += 1
                    if row_count <= max_rows_per_sheet:
                        cells = [str(c) if c is not None else "" for c in row[:15]]
                        if any(cells):
                            rows_preview.append(" | ".join(cells))
                summary_text = (
                    f"Sheet: {sheet_name} (rows_scanned={row_count})\n"
                    + "\n".join(rows_preview)
                ).strip()
                if summary_text:
                    chunks.append(
                        EvidenceChunk(
                            chunk_id=f"{paper_id}::{rel_path}::sheet_{s_idx}",
                            paper_id=paper_id,
                            source_file=rel_path,
                            source_type="excel",
                            section=f"Sheet: {sheet_name}",
                            line_start=1,
                            line_end=min(row_count, max_rows_per_sheet),
                            text=summary_text,
                        )
                    )
        finally:
            wb.close()
    elif suffix == ".xls":
        wb = xlrd.open_workbook(str(excel_path), on_demand=True)
        try:
            for s_idx in range(wb.nsheets):
                sheet = wb.sheet_by_index(s_idx)
                rows_preview = []
                limit = min(sheet.nrows, max_rows_per_sheet)
                for r in range(limit):
                    cells = [str(sheet.cell_value(r, c)) for c in range(min(sheet.ncols, 15))]
                    if any(c.strip() for c in cells):
                        rows_preview.append(" | ".join(cells))
                summary_text = (
                    f"Sheet: {sheet.name} (total_rows={sheet.nrows}, total_cols={sheet.ncols})\n"
                    + "\n".join(rows_preview)
                ).strip()
                if summary_text:
                    chunks.append(
                        EvidenceChunk(
                            chunk_id=f"{paper_id}::{rel_path}::sheet_{s_idx}",
                            paper_id=paper_id,
                            source_file=rel_path,
                            source_type="excel",
                            section=f"Sheet: {sheet.name}",
                            line_start=1,
                            line_end=limit,
                            text=summary_text,
                        )
                    )
        finally:
            wb.release_resources()
    return chunks


def index_rdata(
    paper_id: str,
    rda_path: Path,
    rel_path: str,
    max_rows_per_obj: int = 15,
) -> list[EvidenceChunk]:
    """Index R binary (.rda/.rds/.rdata) objects, shapes, columns, and sample rows via rdata."""
    try:
        import rdata
    except ImportError:
        return []

    chunks: list[EvidenceChunk] = []
    try:
        parsed = rdata.parser.parse_file(rda_path)
        converted = rdata.conversion.convert(parsed)
    except Exception:
        return []

    items = converted.items() if isinstance(converted, dict) else [("object", converted)]
    for idx, (obj_name, obj) in enumerate(items):
        if hasattr(obj, "shape") and hasattr(obj, "columns"):
            cols = [str(c) for c in list(obj.columns)[:15]]
            head_str = obj.head(max_rows_per_obj).to_string(max_cols=12)
            text = f"R object: {obj_name} shape={obj.shape}\ncolumns={cols}\n{head_str}"
        else:
            text = f"R object: {obj_name} type={type(obj).__name__}\n{str(obj)[:1200]}"
        chunks.append(
            EvidenceChunk(
                chunk_id=f"{paper_id}::{rel_path}::obj_{idx}",
                paper_id=paper_id,
                source_file=rel_path,
                source_type="r_doc",
                section=f"R: {obj_name}",
                line_start=1,
                line_end=max_rows_per_obj,
                text=text.strip(),
            )
        )
    return chunks


def discover_paper_dirs(collection_dir: Path) -> list[Path]:
    """Find paper directories inside a collection directory."""
    nested = collection_dir / "AI_Robotix_Hackathon_Papers"
    root = nested if nested.is_dir() else collection_dir
    return sorted([p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")])


def index_paper_folder(paper_dir: Path) -> list[EvidenceChunk]:
    """Index all supported files inside a single paper directory."""
    paper_id = paper_dir.name
    all_chunks: list[EvidenceChunk] = []

    for path in sorted(paper_dir.rglob("*")):
        if not path.is_file():
            continue
        rel_path = path.relative_to(paper_dir).as_posix()
        ext = path.suffix.lower()

        if ext == ".pdf":
            all_chunks.extend(index_pdf(paper_id, path, rel_path))
        elif ext == ".csv":
            all_chunks.extend(index_csv_or_text(paper_id, path, rel_path, "csv"))
        elif ext in {".xlsx", ".xls"}:
            all_chunks.extend(index_excel(paper_id, path, rel_path))
        elif ext in {".rda", ".rds", ".rdata"}:
            all_chunks.extend(index_rdata(paper_id, path, rel_path))
        elif ext in {".rd"}:
            all_chunks.extend(index_csv_or_text(paper_id, path, rel_path, "r_doc"))
        elif ext in {".r", ".py", ".sh"}:
            all_chunks.extend(index_csv_or_text(paper_id, path, rel_path, "code"))
        elif ext in TEXT_EXTS or path.name in TEXT_NAMES:
            all_chunks.extend(index_csv_or_text(paper_id, path, rel_path, "text"))

    return all_chunks

