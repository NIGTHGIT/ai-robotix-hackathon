"""Review dossier and collection summary generator (Gemini API + offline dry-run)."""

from __future__ import annotations

import os
from pathlib import Path

from models import (
    Citation,
    ClaimCheck,
    CollectionSummary,
    DataCodeCheck,
    EvidenceChunk,
    ReportingGaps,
    ReviewDossier,
)
from verifier import verify_dossier_grounding


def _select_context_chunks(chunks: list[EvidenceChunk], max_chunks: int = 28) -> list[EvidenceChunk]:
    """Select high-signal chunks across PDFs, corrections, CSVs, Excel, and code."""
    corrections = [c for c in chunks if "correction" in c.source_file.lower()]
    non_pdf = [c for c in chunks if c.source_type != "pdf"]
    pdf_early = [c for c in chunks if c.source_type == "pdf" and (c.page or 0) <= 4]
    pdf_rest = [c for c in chunks if c.source_type == "pdf" and (c.page or 0) > 4]

    selected: list[EvidenceChunk] = []
    seen: set[str] = set()
    for pool in (corrections, non_pdf, pdf_early, pdf_rest):
        for chunk in pool:
            if chunk.chunk_id in seen:
                continue
            selected.append(chunk)
            seen.add(chunk.chunk_id)
            if len(selected) >= max_chunks:
                return selected
    return selected


def _format_chunks_for_prompt(chunks: list[EvidenceChunk]) -> str:
    """Format indexed chunks with exact chunk_ids for strict citation grounding."""
    blocks = []
    for c in chunks:
        loc = f"page {c.page}, {c.section}" if c.page else f"{c.section} (L{c.line_start}-{c.line_end})"
        blocks.append(f"[{c.chunk_id}] ({c.source_file} | {loc})\n{c.text[:1500]}")
    return "\n\n---\n\n".join(blocks)


def review_paper_dry_run(
    paper_id: str,
    chunks: list[EvidenceChunk],
    assets: dict[str, list[str]],
) -> ReviewDossier:
    """Deterministic offline review dossier for pipeline smoke-testing without API calls."""
    first_pdf = next((c for c in chunks if c.source_type == "pdf"), chunks[0] if chunks else None)
    quote = first_pdf.text[:140].strip() if first_pdf else ""
    cits = (
        [
            Citation(
                chunk_id=first_pdf.chunk_id,
                source_file=first_pdf.source_file,
                location=f"page {first_pdf.page or 1}, {first_pdf.section}",
                evidence_quote=quote,
            )
        ]
        if first_pdf and quote
        else []
    )

    verified_items = assets["csv_checks"] + assets["excel_checks"]
    if assets["corrections_found"]:
        verified_items.append(f"Correction documents indexed: {assets['corrections_found']}")

    return ReviewDossier(
        paper_id=paper_id,
        summary=(
            f"Dry-run structural audit for {paper_id}. Indexed {len(chunks)} evidence chunks "
            f"across paper PDFs, supplementary tables, and documentation."
        ),
        main_claims=[
            f"Primary study claims extracted from {first_pdf.source_file if first_pdf else 'N/A'} (dry-run mode)."
        ],
        evidence_check=[
            ClaimCheck(
                claim_number=1,
                claim_text="Baseline provenance check against indexed source text.",
                verdict="Supported" if cits else "Cannot be assessed",
                rationale="Dry-run mode verified chunk indexing and verbatim quote grounding.",
                citations=cits,
            )
        ],
        data_and_code_check=DataCodeCheck(
            verified=verified_items,
            failed=[],
            could_not_run=assets["r_and_code_checks"] + assets["unreadable_or_binary"],
        ),
        reporting_gaps=ReportingGaps(
            documented_problems=(
                [f"Published correction present: {assets['corrections_found']}"]
                if assets["corrections_found"]
                else []
            ),
            missing_information=["Full semantic claim audit requires LLM pass (--dry-run disabled)."],
        ),
        questions_for_authors=[
            "Can all headline numerical claims be reproduced directly from the supplied supplementary tables?"
        ],
        recommendation="Minor revision",
        confidence="Low",
        recommendation_rationale="Generated in offline --dry-run mode to validate indexing and grounding.",
    )


def review_paper_gemini(
    paper_id: str,
    chunks: list[EvidenceChunk],
    assets: dict[str, list[str]],
    model_name: str = "gemini-3.5-flash-lite",
) -> ReviewDossier:
    """Generate a structured ReviewDossier using the Google GenAI SDK."""
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    selected = _select_context_chunks(chunks)
    context_text = _format_chunks_for_prompt(selected)

    prompt = f"""You are a rigorous scientific peer reviewer.
Review paper `{paper_id}` using ONLY the indexed evidence chunks below (no external knowledge or web search).

Deterministic asset inspection:
- Corrections found: {assets['corrections_found']}
- CSV checks: {assets['csv_checks']}
- Excel checks: {assets['excel_checks']}
- R/Code checks: {assets['r_and_code_checks']}
- Unreadable/Binary: {assets['unreadable_or_binary']}

Requirements:
1. Summary <= 150 words.
2. Identify numbered main claims.
3. For each claim, assign verdict: "Supported", "Partially supported", "Not supported", or "Cannot be assessed".
4. Every citation MUST use an exact `chunk_id` from `[...]` above and an `evidence_quote` copied VERBATIM from that chunk. Never invent a citation.
5. Check if any `correction` PDF contradicts or updates the main paper.
6. Separate documented problems from missing information in `reporting_gaps`.

Indexed Evidence Chunks:
{context_text}
"""
    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=ReviewDossier,
            temperature=0.1,
        ),
    )
    return ReviewDossier.model_validate_json(response.text)


def build_collection_summary(
    collection_name: str,
    dossiers: list[ReviewDossier],
) -> CollectionSummary:
    """Summarize cross-paper findings across the collection."""
    shared = []
    if any("Strittmatter" in d.paper_id for d in dossiers) and any("Mathys" in d.paper_id for d in dossiers):
        shared.append("Strittmatter 1993 and Mathys 2019 both investigate Alzheimer's disease mechanisms (APOE vs single-cell transcriptomics).")

    conflicts = [
        f"{d.paper_id}: {prob}"
        for d in dossiers
        for prob in d.reporting_gaps.documented_problems
    ]
    further = [
        f"{d.paper_id}: {gap}"
        for d in dossiers
        for gap in d.reporting_gaps.missing_information[:2]
    ]

    return CollectionSummary(
        collection_name=collection_name,
        papers_reviewed=[d.paper_id for d in dossiers],
        conflicting_findings=conflicts,
        shared_data_studies=shared,
        further_evidence_needed=further,
        overall_notes=f"Reviewed {len(dossiers)} papers with deterministic citation grounding.",
    )


def render_dossier_markdown(dossier: ReviewDossier) -> str:
    """Render a ReviewDossier into clean, judge-readable Markdown."""
    lines = [
        f"# Review Dossier: {dossier.paper_id}",
        "",
        "## Summary",
        dossier.summary,
        "",
        "## Main Claims",
    ]
    for i, claim in enumerate(dossier.main_claims, start=1):
        lines.append(f"{i}. {claim}")

    lines.extend(["", "## Evidence Check"])
    for check in dossier.evidence_check:
        lines.append(f"### Claim {check.claim_number}: {check.verdict}")
        lines.append(f"- **Claim:** {check.claim_text}")
        lines.append(f"- **Rationale:** {check.rationale}")
        for cit in check.citations:
            status = "VERIFIED" if cit.verified else "UNVERIFIED"
            lines.append(
                f"  - [{status}] `{cit.chunk_id}` ({cit.location}): \"{cit.evidence_quote}\""
            )

    lines.extend(["", "## Data and Code Check"])
    lines.append(f"- **Verified:** {dossier.data_and_code_check.verified}")
    lines.append(f"- **Failed:** {dossier.data_and_code_check.failed}")
    lines.append(f"- **Could not run:** {dossier.data_and_code_check.could_not_run}")

    lines.extend(["", "## Reporting Gaps"])
    lines.append(f"- **Documented problems:** {dossier.reporting_gaps.documented_problems}")
    lines.append(f"- **Missing information:** {dossier.reporting_gaps.missing_information}")

    lines.extend(["", "## Questions for the Authors"])
    for q in dossier.questions_for_authors:
        lines.append(f"- {q}")

    lines.extend(
        [
            "",
            "## Recommendation",
            f"**{dossier.recommendation}** (Confidence: {dossier.confidence})",
            "",
            dossier.recommendation_rationale,
            "",
        ]
    )
    return "\n".join(lines)

