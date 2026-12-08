"""Provenance-preserving indexer for scientific papers, supplements, data, and code."""

from __future__ import annotations

import gzip
import json
import re
import zipfile
from pathlib import Path

import openpyxl
import xlrd

from models import EvidenceChunk

SECTION_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s+)?"
    r"(abstract|summary|introduction|background|related work|literature review|"
    r"methods|materials and methods|patients and methods|methodology|"
    r"experimental setup|experiments|statistical analysis|results|findings|"
    r"discussion|limitations|conclusions?|references(?: and notes)?|"
    r"acknowledg(?:e)?ments|data availability|code availability|"
    r"author correction|correction|supplementary)\b",
    re.IGNORECASE,
)

TEXT_EXTS = {".md", ".txt", ".rd", ".json", ".yaml", ".yml"}
CODE_EXTS = {".r", ".py", ".sh", ".m", ".jl"}
TEXT_NAMES = {"DESCRIPTION", "LICENSE", "README"}

_PROHIBITED_ASSESSMENT_PARTS = re.compile(
    r"(?:^|[^a-z0-9])(?:correction|errat(?:um|a)?|retraction|replication|reanalysis|peer[ _-]?review|commentary)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)
_PROHIBITED_ASSESSMENT_TITLE = re.compile(
    r"^(?:author\s+correction|correction\s+(?:to|of|for)\b|errat(?:um|a)\b|retraction\b|"
    r"peer\s+review(?:\s+report)?\b|reviewer\s+(?:report|comments?)\b|response\s+to\s+reviewers\b|"
    r"commentary\b|replication\s+(?:study|of)\b|reanalysis\s+(?:of|study)\b)",
    re.IGNORECASE,
)
_PROHIBITED_ASSESSMENT_REFERENCE = re.compile(
    r"(?:correction|errat(?:um|a)?|retraction|replication|reanalysis|peer[ _-]?review|commentary)"
    r"[^\n]{0,160}\.(?:pdf|md|txt|html?)\b",
    re.IGNORECASE,
)


def is_prohibited_assessment_file(path: Path, *, file_path: Path | None = None) -> bool:
    """Exclude prohibited assessments by filename and, when available, document title."""
    if any(_PROHIBITED_ASSESSMENT_PARTS.search(part) for part in path.parts):
        return True
    if file_path is None or file_path.suffix.lower() not in {".pdf", ".md", ".txt", ".rd"}:
        return False

    try:
        if file_path.suffix.lower() == ".pdf":
            import pymupdf

            with pymupdf.open(file_path) as doc:
                header = doc[0].get_text("text") if len(doc) else ""
        else:
            header = "\n".join(file_path.read_text(encoding="utf-8", errors="replace").splitlines()[:12])
    except Exception:
        return False

    title_lines = [re.sub(r"^\s*#+\s*", "", line).strip() for line in header.splitlines() if line.strip()]
    return any(_PROHIBITED_ASSESSMENT_TITLE.search(line) for line in title_lines[:8])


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


def extract_pdf_pages(pdf_path: Path, max_pages: int = 200) -> list[str]:
    """Extract per-page text using PyMuPDF (AGPL-3.0) with pdfplumber (MIT) fallback and OCR."""
    pages: list[str] = []
    try:
        import pymupdf
        doc = pymupdf.open(pdf_path)
        try:
            for idx in range(min(len(doc), max_pages)):
                txt = doc[idx].get_text("text") or ""
                if not txt.strip():
                    try:
                        import io
                        import pytesseract
                        from PIL import Image
                        pix = doc[idx].get_pixmap(dpi=220)
                        txt = pytesseract.image_to_string(Image.open(io.BytesIO(pix.tobytes("png"))))
                    except Exception:
                        txt = ""
                pages.append(txt)
        finally:
            doc.close()
        return pages
    except ImportError:
        pass

    import pdfplumber
    with pdfplumber.open(pdf_path) as pdf:
        for idx, page in enumerate(pdf.pages[:max_pages]):
            txt = page.extract_text() or ""
            if not txt.strip():
                try:
                    import pytesseract
                    img = page.to_image(resolution=220).original
                    txt = pytesseract.image_to_string(img)
                except Exception:
                    txt = ""
            pages.append(txt)
    return pages


def index_pdf(paper_id: str, pdf_path: Path, rel_path: str) -> list[EvidenceChunk]:
    """Index a PDF page-by-page preserving page numbers, sections, and character spans."""
    chunks: list[EvidenceChunk] = []
    current_section = "Front Matter"
    pages = extract_pdf_pages(pdf_path)
    for page_idx, page_text in enumerate(pages):
        page_num = page_idx + 1
        printed_match = re.search(r"(?m)^\s*(\d{3,4}(?:-[a-z])?)\s*$", page_text, re.IGNORECASE)
        if not printed_match:
            printed_match = re.search(r"(?i)(?:N Engl J Med|PNAS|Science|Nature)\s+\d{4};\d+:([0-9]{3,4}(?:-[a-z])?)", page_text)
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
    return chunks


def index_csv_or_text(
    paper_id: str,
    file_path: Path,
    rel_path: str,
    source_type: str,
    lines_per_chunk: int = 40,
    max_lines: int = 2000,
) -> list[EvidenceChunk]:
    """Index a CSV, TSV, R doc, code, or text file with exact 1-based line ranges."""
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    lines = raw.splitlines()[:max_lines]
    if file_path.stem.upper() == "README":
        # README metadata may point to a prohibited assessment file. Keep the
        # rest of the README, but do not expose that assessment or its contents
        # to the reviewer through an indexed reference line.
        lines = [line for line in lines if not _PROHIBITED_ASSESSMENT_REFERENCE.search(line)]
    if not lines:
        return []

    chunks: list[EvidenceChunk] = []
    for start in range(0, len(lines), lines_per_chunk):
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


def index_ipynb(paper_id: str, nb_path: Path, rel_path: str) -> list[EvidenceChunk]:
    """Extract and index code and markdown cells from a Jupyter notebook."""
    try:
        nb = json.loads(nb_path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return []
    chunks: list[EvidenceChunk] = []
    for idx, cell in enumerate(nb.get("cells", [])):
        ctype = cell.get("cell_type", "code")
        src = "".join(cell.get("source", [])) if isinstance(cell.get("source"), list) else str(cell.get("source", ""))
        src = src.strip()
        if not src:
            continue
        chunks.append(
            EvidenceChunk(
                chunk_id=f"{paper_id}::{rel_path}::cell_{idx}",
                paper_id=paper_id,
                source_file=rel_path,
                source_type="code" if ctype == "code" else "text",
                section=f"Notebook cell {idx + 1} ({ctype})",
                line_start=1,
                line_end=len(src.splitlines()),
                text=src[:1800],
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
                for row in ws.iter_rows(max_row=max_rows_per_sheet, values_only=True):
                    row_count += 1
                    cells = [str(c) if c is not None else "" for c in row[:15]]
                    if any(cells):
                        rows_preview.append(" | ".join(cells))
                total_rows = ws.max_row if isinstance(ws.max_row, int) and ws.max_row >= row_count else row_count
                summary_text = (f"Sheet: {sheet_name} (rows_scanned={total_rows})\n" + "\n".join(rows_preview)).strip()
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
                summary_text = (f"Sheet: {sheet.name} (total_rows={sheet.nrows}, total_cols={sheet.ncols})\n" + "\n".join(rows_preview)).strip()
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


def index_parquet_or_hdf(paper_id: str, file_path: Path, rel_path: str) -> list[EvidenceChunk]:
    """Index Parquet or HDF5 (.h5/.h5ad) schema/keys when optional libraries are available."""
    ext = file_path.suffix.lower()
    if ext == ".parquet":
        try:
            import pandas as pd
            df = pd.read_parquet(file_path)
            text = f"Parquet shape={df.shape} columns={list(df.columns)[:20]}\n{df.head(15).to_string(max_cols=12)}"
            return [EvidenceChunk(chunk_id=f"{paper_id}::{rel_path}::obj_0", paper_id=paper_id, source_file=rel_path, source_type="csv", section="Parquet", line_start=1, line_end=15, text=text)]
        except Exception:
            return []
    if ext in {".h5", ".h5ad"}:
        try:
            import h5py
            with h5py.File(file_path, "r") as f:
                keys = list(f.keys())[:30]
            text = f"HDF5/AnnData keys={keys}"
            return [EvidenceChunk(chunk_id=f"{paper_id}::{rel_path}::obj_0", paper_id=paper_id, source_file=rel_path, source_type="text", section="HDF5", line_start=1, line_end=1, text=text)]
        except Exception:
            return []
    return []


def index_compressed_preview(paper_id: str, file_path: Path, rel_path: str) -> list[EvidenceChunk]:
    """Safely preview .gz text or .zip manifest without unbounded extraction."""
    ext = file_path.suffix.lower()
    try:
        if ext == ".gz":
            with gzip.open(file_path, "rt", encoding="utf-8", errors="replace") as f:
                lines = [f.readline() for _ in range(30)]
            txt = "".join(lines).strip()
            if txt:
                return [EvidenceChunk(chunk_id=f"{paper_id}::{rel_path}::L1-30", paper_id=paper_id, source_file=rel_path, source_type="text", section="Gzip preview", line_start=1, line_end=30, text=txt)]
        elif ext == ".zip":
            with zipfile.ZipFile(file_path, "r") as zf:
                names = [n for n in zf.namelist()[:40] if not n.startswith("__MACOSX")]
            if names:
                return [EvidenceChunk(chunk_id=f"{paper_id}::{rel_path}::manifest", paper_id=paper_id, source_file=rel_path, source_type="text", section="Zip manifest", line_start=1, line_end=len(names), text="\n".join(names))]
    except Exception:
        pass
    return []


def discover_paper_dirs(collection_dir: Path) -> list[Path]:
    """Find paper directories inside a collection, tolerating wrappers and single-paper roots."""
    if not collection_dir.is_dir():
        return []

    def _has_pdf(d: Path) -> bool:
        return any(f.is_file() and f.suffix.lower() == ".pdf" for f in d.iterdir())

    if _has_pdf(collection_dir):
        return [collection_dir]

    curr = collection_dir
    for _ in range(4):
        subdirs = sorted(d for d in curr.iterdir() if d.is_dir() and not d.name.startswith("."))
        if not subdirs:
            return []
        if len(subdirs) == 1 and not _has_pdf(subdirs[0]) and any(x.is_dir() for x in subdirs[0].iterdir()):
            curr = subdirs[0]
            continue
        return subdirs
    return []


def _index_single_file(paper_id: str, path: Path, rel_path: str, cache: object | None = None) -> list[EvidenceChunk]:
    ext = path.suffix.lower()
    cache_key = ""
    if cache is not None:
        cached, cache_key = cache.get_chunks(path, paper_id, rel_path)  # type: ignore[attr-defined]
        if cached is not None:
            return cached

    extracted: list[EvidenceChunk] = []
    if ext == ".pdf":
        extracted = index_pdf(paper_id, path, rel_path)
    elif ext in {".csv", ".tsv"}:
        extracted = index_csv_or_text(paper_id, path, rel_path, "csv")
    elif ext in {".xlsx", ".xls"}:
        extracted = index_excel(paper_id, path, rel_path)
    elif ext in {".rda", ".rds", ".rdata"}:
        extracted = index_rdata(paper_id, path, rel_path)
    elif ext == ".ipynb":
        extracted = index_ipynb(paper_id, path, rel_path)
    elif ext in {".parquet", ".h5", ".h5ad"}:
        extracted = index_parquet_or_hdf(paper_id, path, rel_path)
    elif ext in {".gz", ".zip"}:
        extracted = index_compressed_preview(paper_id, path, rel_path)
    elif ext == ".rd":
        extracted = index_csv_or_text(paper_id, path, rel_path, "r_doc")
    elif ext in CODE_EXTS:
        extracted = index_csv_or_text(paper_id, path, rel_path, "code")
    elif ext in TEXT_EXTS or path.name.upper() in TEXT_NAMES:
        extracted = index_csv_or_text(paper_id, path, rel_path, "text")

    if cache is not None and cache_key and extracted:
        cache.put_chunks(cache_key, extracted)  # type: ignore[attr-defined]
    return extracted


def index_paper_folder(paper_dir: Path, *, use_extraction_cache: bool = True) -> list[EvidenceChunk]:
    """Index all supported files inside a single paper directory concurrently."""
    from concurrent.futures import ThreadPoolExecutor

    paper_id = paper_dir.name
    files = [
        (path, path.relative_to(paper_dir).as_posix())
        for path in sorted(paper_dir.rglob("*"))
        if path.is_file()
        and "__pycache__" not in path.parts
        and not any(p.startswith(".") for p in path.relative_to(paper_dir).parts)
        and not is_prohibited_assessment_file(path.relative_to(paper_dir), file_path=path)
    ]
    if not files:
        return []

    cache = None
    if use_extraction_cache:
        try:
            from perf import ExtractionCache
            cache = ExtractionCache()
        except Exception:
            cache = None

    all_chunks: list[EvidenceChunk] = []
    if len(files) == 1:
        p, rel = files[0]
        all_chunks.extend(_index_single_file(paper_id, p, rel, cache))
    else:
        with ThreadPoolExecutor(max_workers=min(2, len(files))) as pool:
            for res in pool.map(lambda item: _index_single_file(paper_id, item[0], item[1], cache), files):
                all_chunks.extend(res)
    return all_chunks
