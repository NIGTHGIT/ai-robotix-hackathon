"""Pydantic schemas for provenance-indexed chunks, claims, dossiers, and collection summaries."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


VerdictType = Literal[
    "Supported",
    "Partially supported",
    "Not supported",
    "Cannot be assessed",
]

RecommendationType = Literal[
    "Accept",
    "Minor revision",
    "Major revision",
    "Reject",
]

ConfidenceType = Literal["High", "Medium", "Low"]


class EvidenceChunk(BaseModel):
    """A single provenance-tracked text or data segment from a paper folder."""

    chunk_id: str
    paper_id: str
    source_file: str
    source_type: Literal["pdf", "csv", "excel", "text", "r_doc", "code"]
    page: int | None = None
    printed_page: str | None = None
    section: str = "Unknown"
    char_start: int | None = None
    char_end: int | None = None
    line_start: int | None = None
    line_end: int | None = None
    text: str


class Citation(BaseModel):
    """Exact traceable reference to an indexed chunk and verbatim quote."""

    chunk_id: str
    source_file: str
    location: str = Field(
        description="Human-readable location e.g. 'page 3, Results' or 'table_3.csv:L1-L12'"
    )
    evidence_quote: str = Field(
        description="Verbatim substring from the cited chunk supporting the assessment"
    )
    pdf_page: int | None = None
    printed_page: str | None = None
    paragraph: str | None = None
    figure_table: str | None = None
    sheet_or_cells: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    why_relevant: str | None = None
    verified: bool = Field(
        default=False,
        description="True only if deterministic grounding check confirmed chunk_id and quote",
    )


class SubClaimCheck(BaseModel):
    """Atomic verifiable sub-claim decomposed from a complex main claim."""

    subclaim_id: str
    text: str
    verdict: VerdictType
    rationale: str
    citations: list[Citation] = Field(default_factory=list)


class ClaimCheck(BaseModel):
    """Assessment of a single numbered claim from the paper."""

    claim_id: str | None = None
    claim_number: int
    claim_text: str
    verdict: VerdictType
    rationale: str
    subclaims: list[SubClaimCheck] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)


class QuantitativeCheck(BaseModel):
    """Independent deterministic or statistical verification against supplied data."""

    claim_or_metric: str
    data_used: str
    procedure: str
    recomputed_result: str
    published_result: str
    difference: str
    conclusion: str
    status: Literal["verified", "discrepancy", "not_reproducible"] = "verified"


class DataCodeCheck(BaseModel):
    """Summary of what supplementary data/code was verified, failed, or could not run."""

    verified: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)
    could_not_run: list[str] = Field(default_factory=list)
    quantitative_checks: list[QuantitativeCheck] = Field(default_factory=list)
    reproducible_with_available_data: list[str] = Field(default_factory=list)
    missing_for_full_reproduction: list[str] = Field(default_factory=list)


class InconsistencyItem(BaseModel):
    """Structured analysis of a potential numerical or methodological inconsistency."""

    category: Literal[
        "confirmed_error",
        "apparent_discrepancy",
        "different_populations",
        "insufficient_info",
    ]
    description: str
    evidence_source: str
    locations: list[str] = Field(default_factory=list)
    explanation: str
    severity: Literal["high", "medium", "low"] = "medium"
    confidence: ConfidenceType = "Medium"


class ReportingGaps(BaseModel):
    """Separates documented problems, inconsistencies, missing info, and design limitations."""

    documented_problems: list[str] = Field(default_factory=list)
    possible_inconsistencies: list[InconsistencyItem] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    experimental_design_limitations: list[str] = Field(default_factory=list)


class ReviewDossier(BaseModel):
    """Complete 7-section Review Dossier for one paper."""

    paper_id: str
    summary: str = Field(description="What the paper claims, in 150 words or fewer")
    main_claims: list[str]
    evidence_check: list[ClaimCheck]
    data_and_code_check: DataCodeCheck
    reporting_gaps: ReportingGaps
    questions_for_authors: list[str]
    recommendation: RecommendationType
    confidence: ConfidenceType
    recommendation_rationale: str
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    audit_limitations: list[str] = Field(default_factory=list)


class CollectionSummary(BaseModel):
    """Cross-paper synthesis across the entire collection."""

    collection_name: str
    papers_reviewed: list[str]
    conflicting_findings: list[str] = Field(default_factory=list)
    shared_data_studies: list[str] = Field(default_factory=list)
    further_evidence_needed: list[str] = Field(default_factory=list)
    overall_notes: str = ""

