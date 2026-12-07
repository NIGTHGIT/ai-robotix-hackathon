"""Pydantic schemas for provenance-indexed chunks, claims, dossiers, and collection summaries."""

from __future__ import annotations

import re
from typing import Literal
from pydantic import BaseModel, Field, field_validator


def _token(value: str) -> str:
    """Normalize a free-text enum value to a comparable token (``Partially supported`` -> ``partially_supported``)."""
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def _coerce_choice(
    value: object,
    aliases: dict[str, str],
    allowed: tuple[str, ...],
    default: str | None = None,
) -> object:
    """Map common LLM enum variants onto the canonical literal.

    Exact values are preserved; known aliases are mapped; otherwise the first
    matching alias substring wins (aliases are ordered, so negatives such as
    ``not_supported`` are checked before ``supported``). Unknown values fall
    back to ``default`` when provided so one malformed field cannot discard a
    whole dossier.
    """
    if not isinstance(value, str):
        return value
    raw = value.strip()
    if raw in allowed:
        return raw
    token = _token(raw)
    if token in aliases:
        return aliases[token]
    for alias, canonical in aliases.items():
        if len(alias) >= 4 and alias in token:
            return canonical
    return default if default is not None else raw


_VERDICT_ALIASES: dict[str, str] = {
    "partially_supported": "Partially supported",
    "partially_support": "Partially supported",
    "partly_supported": "Partially supported",
    "partially": "Partially supported",
    "partial": "Partially supported",
    "mixed": "Partially supported",
    "not_supported": "Not supported",
    "not_support": "Not supported",
    "unsupported": "Not supported",
    "contradicted": "Not supported",
    "refuted": "Not supported",
    "cannot_be_assessed": "Cannot be assessed",
    "cannot_assess": "Cannot be assessed",
    "cannot_be_evaluated": "Cannot be assessed",
    "not_assessable": "Cannot be assessed",
    "unassessable": "Cannot be assessed",
    "not_enough_evidence": "Cannot be assessed",
    "insufficient_evidence": "Cannot be assessed",
    "supported": "Supported",
    "support": "Supported",
    "verified": "Supported",
    "confirmed": "Supported",
}

_RECOMMENDATION_ALIASES: dict[str, str] = {
    "accept": "Accept",
    "accepted": "Accept",
    "accept_as_is": "Accept",
    "publish": "Accept",
    "minor_revision": "Minor revision",
    "minor_revisions": "Minor revision",
    "minor": "Minor revision",
    "accept_with_minor_revisions": "Minor revision",
    "major_revision": "Major revision",
    "major_revisions": "Major revision",
    "major": "Major revision",
    "reject": "Reject",
    "rejected": "Reject",
    "rejection": "Reject",
}

_CONFIDENCE_ALIASES: dict[str, str] = {
    "high": "High",
    "medium": "Medium",
    "moderate": "Medium",
    "mid": "Medium",
    "low": "Low",
}

_QUANT_STATUS_ALIASES: dict[str, str] = {
    "verified": "verified",
    "verify": "verified",
    "ok": "verified",
    "pass": "verified",
    "passed": "verified",
    "match": "verified",
    "matches": "verified",
    "consistent": "verified",
    "reproduced": "verified",
    "success": "verified",
    "discrepancy": "discrepancy",
    "discrepant": "discrepancy",
    "problem": "discrepancy",
    "issue": "discrepancy",
    "failed": "discrepancy",
    "fail": "discrepancy",
    "mismatch": "discrepancy",
    "inconsistent": "discrepancy",
    "error": "discrepancy",
    "deviation": "discrepancy",
    "contradiction": "discrepancy",
    "not_reproducible": "not_reproducible",
    "not_reproduced": "not_reproducible",
    "cannot_reproduce": "not_reproducible",
    "unreproducible": "not_reproducible",
    "missing": "not_reproducible",
    "insufficient": "not_reproducible",
    "not_run": "not_reproducible",
    "unknown": "not_reproducible",
    "unable": "not_reproducible",
    "not_verified": "not_reproducible",
}

_CATEGORY_ALIASES: dict[str, str] = {
    "confirmed_error": "confirmed_error",
    "confirmed": "confirmed_error",
    "error": "confirmed_error",
    "apparent_discrepancy": "apparent_discrepancy",
    "discrepancy": "apparent_discrepancy",
    "different_populations": "different_populations",
    "different_population": "different_populations",
    "insufficient_info": "insufficient_info",
    "insufficient_information": "insufficient_info",
    "unknown": "insufficient_info",
}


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

    @field_validator("verdict", mode="before")
    @classmethod
    def _normalize_verdict(cls, value: object) -> object:
        return _coerce_choice(value, _VERDICT_ALIASES, ("Supported", "Partially supported", "Not supported", "Cannot be assessed"), default="Cannot be assessed")


class ClaimCheck(BaseModel):
    """Assessment of a single numbered claim from the paper."""

    claim_id: str | None = None
    claim_number: int
    claim_text: str
    verdict: VerdictType
    rationale: str
    subclaims: list[SubClaimCheck] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)

    @field_validator("verdict", mode="before")
    @classmethod
    def _normalize_verdict(cls, value: object) -> object:
        return _coerce_choice(value, _VERDICT_ALIASES, ("Supported", "Partially supported", "Not supported", "Cannot be assessed"), default="Cannot be assessed")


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

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_status(cls, value: object) -> object:
        return _coerce_choice(value, _QUANT_STATUS_ALIASES, ("verified", "discrepancy", "not_reproducible"), default="not_reproducible")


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

    @field_validator("category", mode="before")
    @classmethod
    def _normalize_category(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _CATEGORY_ALIASES,
            ("confirmed_error", "apparent_discrepancy", "different_populations", "insufficient_info"),
            default="insufficient_info",
        )

    @field_validator("severity", mode="before")
    @classmethod
    def _normalize_severity(cls, value: object) -> object:
        return _coerce_choice(
            value,
            {"high": "high", "medium": "medium", "moderate": "medium", "low": "low"},
            ("high", "medium", "low"),
            default="medium",
        )

    @field_validator("confidence", mode="before")
    @classmethod
    def _normalize_confidence(cls, value: object) -> object:
        return _coerce_choice(value, _CONFIDENCE_ALIASES, ("High", "Medium", "Low"), default="Medium")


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
    audit_status: Literal["complete", "contingency"] = "complete"

    @field_validator("recommendation", mode="before")
    @classmethod
    def _normalize_recommendation(cls, value: object) -> object:
        return _coerce_choice(value, _RECOMMENDATION_ALIASES, ("Accept", "Minor revision", "Major revision", "Reject"))

    @field_validator("confidence", mode="before")
    @classmethod
    def _normalize_confidence(cls, value: object) -> object:
        return _coerce_choice(value, _CONFIDENCE_ALIASES, ("High", "Medium", "Low"), default="Low")

    @field_validator("audit_status", mode="before")
    @classmethod
    def _normalize_audit_status(cls, value: object) -> object:
        return _coerce_choice(
            value,
            {
                "complete": "complete",
                "ok": "complete",
                "success": "complete",
                "contingency": "contingency",
                "fallback": "contingency",
                "failed": "contingency",
                "error": "contingency",
            },
            ("complete", "contingency"),
            default="complete",
        )


class CollectionSummary(BaseModel):
    """Cross-paper synthesis across the entire collection."""

    collection_name: str
    papers_reviewed: list[str]
    conflicting_findings: list[str] = Field(default_factory=list)
    shared_data_studies: list[str] = Field(default_factory=list)
    further_evidence_needed: list[str] = Field(default_factory=list)
    overall_notes: str = ""

