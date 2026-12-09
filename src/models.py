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
    "verified": "Verified",
    "supported": "Verified",
    "support": "Verified",
    "confirmed": "Verified",
    "contradicted": "Contradicted",
    "not_supported": "Contradicted",
    "not_support": "Contradicted",
    "unsupported": "Contradicted",
    "refuted": "Contradicted",
    "cannot_be_assessed": "Cannot be assessed",
    "cannot_assess": "Cannot be assessed",
    "cannot_be_evaluated": "Cannot be assessed",
    "not_assessable": "Cannot be assessed",
    "unassessable": "Cannot be assessed",
    "not_enough_evidence": "Cannot be assessed",
    "insufficient_evidence": "Cannot be assessed",
    "partially_supported": "Cannot be assessed",
    "partially_support": "Cannot be assessed",
    "partly_supported": "Cannot be assessed",
    "partially": "Cannot be assessed",
    "partial": "Cannot be assessed",
    "mixed": "Cannot be assessed",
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

_VERIFICATION_CATEGORY_ALIASES: dict[str, str] = {
    "structural": "structural",
    "structure": "structural",
    "integrity": "structural",
    "data_structure": "structural",
    "quantitative": "quantitative",
    "quant": "quantitative",
    "numeric": "quantitative",
    "numerical": "quantitative",
    "methodological": "methodological",
    "methodology": "methodological",
    "methods": "methodological",
    "computational": "computational",
    "computation": "computational",
    "code": "computational",
    "reproduction": "computational",
}

_VERIFICATION_STATUS_ALIASES: dict[str, str] = {
    "execution_error": "execution_error",
    "error": "execution_error",
    "failed_to_run": "execution_error",
    "timeout": "execution_error",
    "satisfactory": "satisfactory",
    "pass": "satisfactory",
    "passed": "satisfactory",
    "verified": "satisfactory",
    "ok": "satisfactory",
    "success": "satisfactory",
    "discrepancy": "discrepancy",
    "fail": "discrepancy",
    "failed": "discrepancy",
    "problem": "discrepancy",
    "mismatch": "discrepancy",
    "inconclusive": "inconclusive",
    "check": "inconclusive",
    "uncertain": "inconclusive",
    "unresolved": "inconclusive",
    "not_performed": "not_performed",
    "unassessed": "not_performed",
    "unassessed_check": "not_performed",
    "not_run": "not_performed",
    "skipped": "not_performed",
    "missing": "not_performed",
}

_FINDING_TYPE_ALIASES: dict[str, str] = {
    "confirmed_error": "confirmed_error",
    "confirmed_arithmetic_error": "confirmed_error",
    "error": "confirmed_error",
    "confirmed_contradiction": "confirmed_contradiction",
    "contradiction": "confirmed_contradiction",
    "apparent_discrepancy": "apparent_discrepancy",
    "discrepancy": "apparent_discrepancy",
    "methodological_limitation": "methodological_limitation",
    "methodological": "methodological_limitation",
    "limitation": "methodological_limitation",
    "missing_information": "missing_information",
    "missing_info": "missing_information",
    "not_reproducible": "not_reproducible",
    "non_reproducible": "not_reproducible",
    "unreproducible": "not_reproducible",
    "insufficient_evidence": "insufficient_evidence",
    "cannot_be_assessed": "insufficient_evidence",
    "insufficient": "insufficient_evidence",
}

_COMPARABILITY_ALIASES: dict[str, str] = {
    "not_equivalent": "not_equivalent",
    "not_equivalent_metric": "not_equivalent",
    "different_metric": "not_equivalent",
    "incomparable": "not_equivalent",
    "different": "not_equivalent",
    "not_applicable": "not_applicable",
    "not_relevant": "not_applicable",
    "na": "not_applicable",
    "equivalent": "equivalent",
    "comparable": "equivalent",
    "same": "equivalent",
    "uncertain": "uncertain",
    "unknown": "uncertain",
    "not_established": "uncertain",
    "unverified": "uncertain",
}

_METRIC_STATUS_ALIASES: dict[str, str] = {
    "consistent": "consistent",
    "verified": "consistent",
    "match": "consistent",
    "matches": "consistent",
    "not_comparable": "not_comparable",
    "incomparable": "not_comparable",
    "discrepancy": "discrepancy",
    "mismatch": "discrepancy",
    "different": "discrepancy",
    "inconclusive": "inconclusive",
    "uncertain": "inconclusive",
    "unknown": "inconclusive",
}

_SAMPLE_ASSESSMENT_ALIASES: dict[str, str] = {
    "confirmed_contradiction": "confirmed_contradiction",
    "contradiction": "confirmed_contradiction",
    "different_populations": "different_populations",
    "different_population": "different_populations",
    "subcohort": "different_populations",
    "subcohorts": "different_populations",
    "apparent_discrepancy": "apparent_discrepancy",
    "discrepancy": "apparent_discrepancy",
    "consistent": "consistent",
    "explained": "consistent",
    "insufficient_info": "insufficient_info",
    "insufficient_information": "insufficient_info",
    "insufficient_evidence": "insufficient_info",
    "unknown": "insufficient_info",
}

_ECON_TYPE_ALIASES: dict[str, str] = {
    "cost_effectiveness": "cost_effectiveness",
    "cost_effectiveness_analysis": "cost_effectiveness",
    "cost_effective": "cost_effectiveness",
    "cea": "cost_effectiveness",
    "cost_utility": "cost_utility",
    "cost_utility_analysis": "cost_utility",
    "cua": "cost_utility",
    "qaly": "cost_utility",
    "cost_benefit": "cost_benefit",
    "cost_benefit_analysis": "cost_benefit",
    "cba": "cost_benefit",
    "cost_comparison": "cost_comparison",
    "comparison_of_costs": "cost_comparison",
    "intervention_cost": "intervention_cost",
    "cost_estimate": "intervention_cost",
    "price_estimate": "intervention_cost",
    "not_an_economic_analysis": "not_an_economic_analysis",
    "none": "not_an_economic_analysis",
    "unclear": "unclear",
}

_ECON_ASSESSMENT_ALIASES: dict[str, str] = {
    "not_supported": "not_supported",
    "unsupported": "not_supported",
    "not_demonstrated": "not_supported",
    "supported": "supported",
    "demonstrated": "supported",
    "partially_supported": "partially_supported",
    "partial": "partially_supported",
    "cannot_be_assessed": "cannot_be_assessed",
    "insufficient": "cannot_be_assessed",
    "unknown": "cannot_be_assessed",
}

_RECOVERY_STATUS_ALIASES: dict[str, str] = {
    "not_needed": "not_needed",
    "not_required": "not_needed",
    "evidence_found": "evidence_found",
    "found": "evidence_found",
    "recovered": "evidence_found",
    "no_evidence": "no_evidence",
    "not_found": "no_evidence",
    "none": "no_evidence",
    "insufficient_evidence": "insufficient_evidence",
    "insufficient": "insufficient_evidence",
    "not_searched": "not_searched",
    "pending": "not_searched",
}


VerdictType = Literal[
    "Verified",
    "Contradicted",
    "Cannot be assessed",
]

ScientificStatusType = Literal[
    "SUPPORTED",
    "PARTIALLY_SUPPORTED",
    "CONTRADICTED",
    "INSUFFICIENT_EVIDENCE",
    "NOT_ASSESSABLE",
]

SupportRelationType = Literal[
    "direct_support",
    "partial_support",
    "contradictory",
    "contextual",
    "insufficient",
    "not_found",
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


EvidenceLifecycleState = Literal[
    "CANDIDATE_FOUND",
    "LOCATION_VERIFIED",
    "TEXT_VERIFIED",
    "RELEVANCE_VERIFIED",
    "SUPPORTS_CLAIM",
    "PARTIALLY_SUPPORTS",
    "CONTRADICTS_CLAIM",
    "REJECTED",
    "UNAVAILABLE",
]


class EvidenceValidationEvent(BaseModel):
    """One ordered, inspectable transition in the evidence validation lifecycle."""

    state: EvidenceLifecycleState
    method: str
    passed: bool | None = None
    rationale: str = ""


_CLAIM_RELATION_ALIASES: dict[str, str] = {
    "not_supported": "insufficient",
    "unsupported": "insufficient",
    "does_not_support": "insufficient",
    "support": "supports",
    "supported": "supports",
    "partial": "partially_supports",
    "partially": "partially_supports",
    "partially_support": "partially_supports",
    "context": "insufficient",
    "contextual": "insufficient",
    "background": "insufficient",
    "contradict": "contradicts",
    "contradicted": "contradicts",
    "unrelated": "irrelevant",
    "not_relevant": "irrelevant",
    "insufficient_evidence": "insufficient",
    "unclear": "insufficient",
    "none": "insufficient",
    "not_found": "unlocated",
    "missing": "unlocated",
}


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
    normalized_quote: str | None = None
    # Exact span of the verified quote inside the cited chunk text. These
    # offsets let the inspector highlight the same literal match the backend
    # verified, without re-implementing every normalization rule in the UI.
    quote_char_start: int | None = None
    quote_char_end: int | None = None
    evidence_type: Literal["pdf_text", "tabular_data", "code", "supplement", "unknown"] | None = None
    claim_relation: Literal["supports", "partially_supports", "contradicts", "irrelevant", "insufficient", "unlocated"] | None = None
    validation_result: Literal[
        "located_relevant",
        "located_irrelevant",
        "contradicts_claim",
        "incomplete_quote",
        "missing_citation",
        "insufficient_evidence",
    ] | None = None
    verified: bool = Field(
        default=False,
        description="True only if deterministic grounding check confirmed chunk_id and quote",
    )
    # Phase 3 provenance fields (kept optional/defaulted for backward compatibility)
    evidence_id: str = ""
    document_id: str = ""
    printed_page_number: str | None = None
    table_name: str | None = None
    figure_name: str | None = None
    table_number: str | None = None
    figure_number: str | None = None
    original_snippet: str = ""
    normalized_snippet: str = ""
    content_hash: str = ""
    extraction_method: str = "deterministic_index"
    retrieval_score: float | None = None
    claim_id: str = ""
    support_relation: SupportRelationType = "not_found"
    evidence_state: Literal[
        "RETRIEVED",
        "LOCATION_VERIFIED",
        "TEXT_VERIFIED",
        "RELEVANCE_VERIFIED",
        "SUPPORTS_CLAIM",
        "REJECTED",
    ] = "RETRIEVED"
    lifecycle_state: EvidenceLifecycleState = "CANDIDATE_FOUND"
    validation_history: list[EvidenceValidationEvent] = Field(default_factory=list)
    # Independent evidence checks. ``verified`` remains a legacy grounding flag;
    # it must not be read as proof that a scientific claim is supported.
    text_exists: bool = False
    location_correct: bool = False
    source_correct: bool = False
    claim_relevant: bool = False
    claim_supported: bool = False
    # Metadata audit flags: a corrected/relocated source or a section mismatch
    # is recorded separately and never silently treated as a grounding match.
    source_relocated: bool = False
    location_section_verified: bool = True
    # How the quote was retrieved (literal text, term search, BM25, semantic).
    # Semantic similarity alone never verifies a citation.
    match_type: Literal["literal", "terms", "bm25", "semantic", "ocr_snapped", "none"] = "none"

    @field_validator("claim_relation", mode="before")
    @classmethod
    def _normalize_claim_relation(cls, value: object) -> object:
        if value is None or value == "":
            return None
        return _coerce_choice(
            value,
            _CLAIM_RELATION_ALIASES,
            ("supports", "partially_supports", "contradicts", "irrelevant", "insufficient", "unlocated"),
            default="insufficient",
        )


EvidenceStateType = Literal[
    "CANDIDATE_FOUND",
    "RETRIEVED",
    "LOCATION_VERIFIED",
    "TEXT_VERIFIED",
    "RELEVANCE_VERIFIED",
    "SUPPORTS_CLAIM",
    "PARTIALLY_SUPPORTS",
    "CONTRADICTS_CLAIM",
    "REJECTED",
    "UNAVAILABLE",
]


class EvidenceCandidate(BaseModel):
    """Independent 6-stage state record for every retrieved/evaluated evidence candidate."""

    evidence_id: str = ""
    chunk_id: str
    source_file: str = ""
    location: str = ""
    quote: str = ""
    retrieval_score: float = 0.0
    state: EvidenceStateType = "RETRIEVED"
    location_verified: bool = False
    text_verified: bool = False
    relevance_verified: bool = False
    supports_claim: bool = False
    rejection_reason: str = ""
    lifecycle_state: EvidenceLifecycleState = "CANDIDATE_FOUND"
    validation_history: list[EvidenceValidationEvent] = Field(default_factory=list)
    source_correct: bool = False
    location_correct: bool = False
    claim_supported: bool = False
    match_type: Literal["literal", "terms", "bm25", "semantic", "ocr_snapped", "none"] = "none"


class CanonicalClaimRecord(BaseModel):
    """Canonical claim registry entry per document for cross-run stability."""

    claim_id: str
    document_id: str
    canonical_text: str
    original_text: str
    claim_type: str = "general"
    subclaims: list[str] = Field(default_factory=list)
    extraction_version: str = "2026-12-07.phase5.v1"
    status: ScientificStatusType = "NOT_ASSESSABLE"
    evidence_ids: list[str] = Field(default_factory=list)
    alignment_note: str = ""


StatisticalDomainType = Literal[
    "association",
    "discrimination",
    "calibration",
    "incremental_utility",
    "general",
]


class DossierIndicators(BaseModel):
    """Independent metrics separating claim verdicts from citation verification."""

    total_claims: int = 0
    supported_claims: int = 0
    partially_supported_claims: int = 0
    contradicted_claims: int = 0
    insufficient_evidence_claims: int = 0
    not_assessable_claims: int = 0
    total_references: int = 0
    located_references: int = 0
    literal_references: int = 0
    grounded_references: int = 0
    verified_references: int = 0
    directly_supporting_references: int = 0
    directly_supporting_claims: int = 0


class VerificationControl(BaseModel):
    """Applicability ledger entry for one quantitative control.

    ``applicability`` says whether the control *could* be evaluated for this
    paper; ``status`` says what happened. A control that is not applicable, or
    impossible to evaluate for lack of data, must never be counted as failed.
    """

    control_id: str
    name: str
    applicability: Literal["applicable", "not_applicable", "cannot_evaluate"] = "cannot_evaluate"
    status: Literal["passed", "failed", "not_evaluated", "inconclusive"] = "not_evaluated"
    evidence: str = ""
    reason: str = ""


class DataVerificationLevel(BaseModel):
    """Explicit 4-level verification record (documental, quantitative consistency, recalculation, computational)."""

    level: Literal[
        "documental_validation",
        "quantitative_consistency",
        "independent_recalculation",
        "computational_reproduction",
    ]
    label: str
    performed: bool = False
    data_used: str = ""
    method: str = ""
    formula: str = ""
    assumptions: str = ""
    sample_size: str = ""
    recomputed_result: str = ""
    published_result: str = ""
    difference: str = ""
    status: str = "not_performed"
    individual_data_available: bool = False
    # What proves the level ran (deterministic engine output, execution log, ...)
    # and what it cannot establish. A level without provenance is not complete.
    provenance: str = ""
    limitations: str = ""
    controls: list[VerificationControl] = Field(default_factory=list)


class SampleDiscrepancyRecord(BaseModel):
    """Classification of sample size / denominator differences across tables/text."""

    sample_sizes: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    analysis_contexts: list[str] = Field(default_factory=list)
    classification: Literal["clarified", "possible_discrepancy", "confirmed_inconsistency"] = "clarified"
    explanation: str = ""


class ClaimChangeLog(BaseModel):
    """Tracks deduplication and cross-run claim changes."""

    merged_claims: list[dict[str, str]] = Field(default_factory=list)
    new_claims: list[str] = Field(default_factory=list)
    modified_claims: list[str] = Field(default_factory=list)
    removed_claims: list[str] = Field(default_factory=list)


class InternalContradiction(BaseModel):
    """Internal dossier contradiction detected between summary, claims, evidence, or tables."""

    contradiction_id: str
    sections_involved: list[str] = Field(default_factory=list)
    snippets: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    compared_values: list[str] = Field(default_factory=list)
    discrepancy_type: str = "numeric_contradiction"
    severity: Literal["high", "medium", "low"] = "high"
    resolution_status: Literal["unresolved", "reconciled", "flagged_for_authors"] = "unresolved"
    explanation: str = ""


class CorrectionRecord(BaseModel):
    """One correction/erratum statement found inside the paper folder."""

    correction_id: str
    correction_file: str
    location: str = ""
    statement: str = ""
    paper_says: str = ""
    status: Literal["already_applied", "not_applied_in_this_copy", "cannot_map"] = "cannot_map"
    affected_claim_ids: list[str] = Field(default_factory=list)
    citation: Citation | None = None


class RecommendationDriver(BaseModel):
    """One reason behind an editorial recommendation, linked to a registered artifact."""

    driver_id: str = ""
    kind: Literal["finding", "claim", "metric", "internal_contradiction", "audit_limitation"] = "finding"
    reference: str = ""
    severity: Literal["high", "medium", "low"] = "medium"
    category: Literal["scientific", "methodological", "statistical", "editorial", "documentation"] = "editorial"
    statement: str = ""
    counted_once: bool = True


class RecommendationExplanation(BaseModel):
    """Structured, reconstructable explanation of why a recommendation was chosen."""

    recommendation: Literal["Accept", "Minor revision", "Major revision", "Reject"] = "Minor revision"
    confidence: ConfidenceType = "Medium"
    policy_version: str = "phase17.v1"
    drivers: list[RecommendationDriver] = Field(default_factory=list)
    excluded: list[RecommendationDriver] = Field(default_factory=list)
    severity_summary: dict[str, int] = Field(default_factory=dict)
    rationale: str = ""


class ConfidenceBreakdown(BaseModel):
    """Separated confidence calibration across extraction, evidence, methodology, and recommendation."""

    documental_extraction: ConfidenceType = "Medium"
    evidence_verification: ConfidenceType = "Medium"
    methodological_evaluation: ConfidenceType = "Medium"
    editorial_recommendation: ConfidenceType = "Medium"
    overall: ConfidenceType = "Medium"
    rationale: str = ""


class PrePublicationCheckItem(BaseModel):
    """Single invariant check in the mandatory pre-publication gate."""

    check_id: str
    name: str
    passed: bool
    blocking: bool = False
    auto_repaired: bool = False
    details: str = ""


class PrePublicationReport(BaseModel):
    """Mandatory pre-publication validation report."""

    passed: bool = True
    blocking_errors: list[str] = Field(default_factory=list)
    pending_issues: list[str] = Field(default_factory=list)
    checks: list[PrePublicationCheckItem] = Field(default_factory=list)


class ContextCoverageStats(BaseModel):
    """Tracks full-document vs initial-context chunk coverage and staged recovery."""

    total_available_chunks: int = 0
    initial_context_chunks: int = 0
    omitted_from_initial_context: int = 0
    later_recovered_chunks: int = 0
    uncovered_claims: int = 0
    initial_selection_note: str = ""


class RunManifest(BaseModel):
    """Execution provenance manifest distinguishing fresh runs vs exact replays."""

    run_id: str
    created_at_iso: str
    run_kind: Literal["fresh", "exact_replay", "config_changed", "docs_changed", "model_changed"] = "fresh"
    model: str
    prompt_version: str
    config: dict[str, object] = Field(default_factory=dict)
    documents_hash: str = ""
    chunks_hash: str = ""
    parent_run_id: str | None = None


VerificationCategory = Literal["structural", "quantitative", "methodological", "computational"]
VerificationStatus = Literal[
    "satisfactory", "discrepancy", "inconclusive", "not_performed", "execution_error", "informational"
]
FindingType = Literal[
    "confirmed_error",
    "confirmed_contradiction",
    "apparent_discrepancy",
    "methodological_limitation",
    "missing_information",
    "not_reproducible",
    "insufficient_evidence",
]
ComparabilityStatus = Literal["equivalent", "not_equivalent", "uncertain", "not_applicable"]
MetricStatus = Literal["consistent", "discrepancy", "not_comparable", "inconclusive"]
SampleAssessment = Literal[
    "consistent",
    "different_populations",
    "apparent_discrepancy",
    "confirmed_contradiction",
    "insufficient_info",
]
EconomicAnalysisType = Literal[
    "intervention_cost",
    "cost_comparison",
    "cost_benefit",
    "cost_effectiveness",
    "cost_utility",
    "not_an_economic_analysis",
    "unclear",
]
EconomicAssessment = Literal["supported", "partially_supported", "not_supported", "cannot_be_assessed"]
RecoveryStatus = Literal["not_needed", "evidence_found", "no_evidence", "insufficient_evidence", "not_searched"]


class MetricSpec(BaseModel):
    """The dimensions that must match before two values can be called the same metric."""

    metric_name: str = ""
    value: str = ""
    definition: str = ""
    unit: str = ""
    denominator: str = ""
    population: str = ""
    sample_size: str = ""
    statistical_model: str = ""
    subgroup: str = ""
    follow_up_period: str = ""
    inclusion_criteria: str = ""
    calculation_method: str = ""
    aggregation_level: str = ""
    confidence_interval: str = ""
    document_version: str = ""
    source_location: str = ""


DifferenceCategory = Literal[
    "real_contradiction",
    "population_difference",
    "methodology_difference",
    "rounding_difference",
    "text_table_figure_difference",
    "insufficient_information",
    "consistent",
]


class MetricComparison(BaseModel):
    """Auditable comparison of a published metric against a recomputed or second published value."""

    comparison_id: str = ""
    published: MetricSpec = Field(default_factory=MetricSpec)
    recomputed: MetricSpec = Field(default_factory=MetricSpec)
    comparability: ComparabilityStatus = "uncertain"
    comparability_reason: str = ""
    difference_category: DifferenceCategory = "insufficient_information"
    differences: list[str] = Field(default_factory=list)
    status: MetricStatus = "inconclusive"
    explanation: str = ""
    citations: list[Citation] = Field(default_factory=list)

    @field_validator("comparability", mode="before")
    @classmethod
    def _normalize_comparability(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _COMPARABILITY_ALIASES,
            ("equivalent", "not_equivalent", "uncertain", "not_applicable"),
            default="uncertain",
        )

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_status(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _METRIC_STATUS_ALIASES,
            ("consistent", "discrepancy", "not_comparable", "inconclusive"),
            default="inconclusive",
        )


class VerificationRecord(BaseModel):
    """One inspectable verification result, classified by verification family."""

    check_id: str = ""
    category: VerificationCategory = "quantitative"
    status: VerificationStatus = "inconclusive"
    description: str = ""
    method: str = ""
    source: str = ""
    details: str = ""
    metric_comparison_id: str | None = None
    finding_type: FindingType | None = None
    # Canonical outcome (decision.QUANTITATIVE_OUTCOMES), shared by the
    # register, findings, indicators and dashboard.
    outcome: str = ""

    @field_validator("category", mode="before")
    @classmethod
    def _normalize_category(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _VERIFICATION_CATEGORY_ALIASES,
            ("structural", "quantitative", "methodological", "computational"),
            default="quantitative",
        )

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_status(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _VERIFICATION_STATUS_ALIASES,
            ("satisfactory", "discrepancy", "inconclusive", "not_performed", "execution_error", "informational"),
            default="inconclusive",
        )

    @field_validator("finding_type", mode="before")
    @classmethod
    def _normalize_finding_type(cls, value: object) -> object:
        if value is None or value == "":
            return None
        return _coerce_choice(
            value,
            _FINDING_TYPE_ALIASES,
            (
                "confirmed_error",
                "confirmed_contradiction",
                "apparent_discrepancy",
                "methodological_limitation",
                "missing_information",
                "not_reproducible",
                "insufficient_evidence",
            ),
            default="insufficient_evidence",
        )


class VerificationSummary(BaseModel):
    """Counts derived deterministically from the verification register."""

    total: int = 0
    executed: int = 0
    satisfactory: int = 0
    discrepancies: int = 0
    inconclusive: int = 0
    not_performed: int = 0
    execution_errors: int = 0
    informational: int = 0
    by_category: dict[str, dict[str, int]] = Field(default_factory=dict)


class VerificationRegister(BaseModel):
    """Complete, individually inspectable verification ledger."""

    records: list[VerificationRecord] = Field(default_factory=list)
    summary: VerificationSummary = Field(default_factory=VerificationSummary)


class SampleSizeInvestigation(BaseModel):
    """Investigation of one reported sample size and the population/analysis it belongs to."""

    investigation_id: str = ""
    population: str = ""
    sample_size: str = ""
    location: str = ""
    analysis_use: str = ""
    exclusions: str = ""
    subcohort: str = ""
    assessment: SampleAssessment = "insufficient_info"
    explanation: str = ""
    citations: list[Citation] = Field(default_factory=list)

    @field_validator("assessment", mode="before")
    @classmethod
    def _normalize_assessment(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _SAMPLE_ASSESSMENT_ALIASES,
            (
                "consistent",
                "different_populations",
                "apparent_discrepancy",
                "confirmed_contradiction",
                "insufficient_info",
            ),
            default="insufficient_info",
        )


class EconomicAnalysisItem(BaseModel):
    """Economic claim classification; a price estimate is not a cost-effectiveness analysis."""

    analysis_id: str = ""
    claimed_type: EconomicAnalysisType = "unclear"
    evidence_quote: str = ""
    citations: list[Citation] = Field(default_factory=list)
    components_present: list[str] = Field(default_factory=list)
    assessment: EconomicAssessment = "cannot_be_assessed"
    explanation: str = ""

    @field_validator("claimed_type", mode="before")
    @classmethod
    def _normalize_claimed_type(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _ECON_TYPE_ALIASES,
            (
                "intervention_cost",
                "cost_comparison",
                "cost_benefit",
                "cost_effectiveness",
                "cost_utility",
                "not_an_economic_analysis",
                "unclear",
            ),
            default="unclear",
        )

    @field_validator("assessment", mode="before")
    @classmethod
    def _normalize_assessment(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _ECON_ASSESSMENT_ALIASES,
            ("supported", "partially_supported", "not_supported", "cannot_be_assessed"),
            default="cannot_be_assessed",
        )


class Finding(BaseModel):
    """Classified finding. Methodological limitations are never presented as scientific errors."""

    finding_id: str = ""
    finding_type: FindingType = "insufficient_evidence"
    statement: str = ""
    evidence_source: str = ""
    locations: list[str] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    severity: Literal["high", "medium", "low"] = "medium"
    confidence: ConfidenceType = "Medium"
    explanation: str = ""
    recommended_action: str = ""
    origin: Literal["deterministic", "reviewer"] = "reviewer"
    # Relationships and lifecycle: a merged finding keeps its evidence in the
    # surviving finding; a related finding stays independent.
    related_finding_ids: list[str] = Field(default_factory=list)
    merged_finding_ids: list[str] = Field(default_factory=list)
    affected_claim_ids: list[str] = Field(default_factory=list)
    resolution_status: Literal["open", "merged", "related", "resolved"] = "open"

    @field_validator("finding_type", mode="before")
    @classmethod
    def _normalize_finding_type(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _FINDING_TYPE_ALIASES,
            (
                "confirmed_error",
                "confirmed_contradiction",
                "apparent_discrepancy",
                "methodological_limitation",
                "missing_information",
                "not_reproducible",
                "insufficient_evidence",
            ),
            default="insufficient_evidence",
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


class EvidenceRecovery(BaseModel):
    """Audit trail for the second evidence search on an unresolved claim."""

    claim_id: str = ""
    claim_text: str = ""
    outcome: RecoveryStatus = "not_searched"
    searched_scope: list[str] = Field(default_factory=list)
    candidate_citations: list[Citation] = Field(default_factory=list)
    verdict_before: VerdictType = "Cannot be assessed"
    verdict_after: VerdictType = "Cannot be assessed"
    explanation: str = ""
    # One consolidated record per claim/sub-claim, with its attempt history.
    subclaim_id: str = ""
    attempts: list[dict[str, str]] = Field(default_factory=list)
    candidates_found: int = 0
    candidates_discarded: int = 0
    evidences_grounded: int = 0
    evidences_relevant: int = 0
    subclaims_supported: int = 0
    verdict_changed: bool = False

    @field_validator("outcome", mode="before")
    @classmethod
    def _normalize_outcome(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _RECOVERY_STATUS_ALIASES,
            ("not_needed", "evidence_found", "no_evidence", "insufficient_evidence", "not_searched"),
            default="not_searched",
        )

    @field_validator("verdict_before", "verdict_after", mode="before")
    @classmethod
    def _normalize_verdict(cls, value: object) -> object:
        return _coerce_choice(value, _VERDICT_ALIASES, ("Verified", "Contradicted", "Cannot be assessed"), default="Cannot be assessed")


class ClaimRecoveryItem(BaseModel):
    """LLM answer to a targeted evidence-recovery request for one unresolved claim."""

    claim_id: str = ""
    claim_number: int | None = None
    verdict: VerdictType = "Cannot be assessed"
    rationale: str = ""
    citations: list[Citation] = Field(default_factory=list)
    outcome: RecoveryStatus = "insufficient_evidence"

    @field_validator("verdict", mode="before")
    @classmethod
    def _normalize_verdict(cls, value: object) -> object:
        return _coerce_choice(value, _VERDICT_ALIASES, ("Verified", "Contradicted", "Cannot be assessed"), default="Cannot be assessed")

    @field_validator("outcome", mode="before")
    @classmethod
    def _normalize_outcome(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _RECOVERY_STATUS_ALIASES,
            ("not_needed", "evidence_found", "no_evidence", "insufficient_evidence", "not_searched"),
            default="insufficient_evidence",
        )


class ClaimRecoveryOutput(BaseModel):
    """Structured output of the targeted evidence-recovery pass."""

    claims: list[ClaimRecoveryItem] = Field(default_factory=list)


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
        return _coerce_choice(value, _VERDICT_ALIASES, ("Verified", "Contradicted", "Cannot be assessed"), default="Cannot be assessed")


class ClaimCheck(BaseModel):
    """Assessment of a single numbered claim from the paper."""

    claim_id: str | None = None
    canonical_claim_id: str | None = None
    claim_number: int
    claim_text: str
    verdict: VerdictType
    scientific_status: ScientificStatusType = "NOT_ASSESSABLE"
    citation_verification_status: Literal["verified", "partial", "unverified", "none"] = "none"
    statistical_domain: StatisticalDomainType = "general"
    non_significant_guard_triggered: bool = False
    rationale: str
    subclaims: list[SubClaimCheck] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    candidate_evidences: list[EvidenceCandidate] = Field(default_factory=list)
    recovery_status: RecoveryStatus = "not_needed"
    recovery_note: str | None = None
    recovery_attempts: int = 0

    @field_validator("verdict", mode="before")
    @classmethod
    def _normalize_verdict(cls, value: object) -> object:
        return _coerce_choice(value, _VERDICT_ALIASES, ("Verified", "Contradicted", "Cannot be assessed"), default="Cannot be assessed")

    @field_validator("recovery_status", mode="before")
    @classmethod
    def _normalize_recovery_status(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _RECOVERY_STATUS_ALIASES,
            ("not_needed", "evidence_found", "no_evidence", "insufficient_evidence", "not_searched"),
            default="not_needed",
        )


class ExecutionRecord(BaseModel):
    """Structured provenance for one deterministic quantitative operation.

    A record proves *what ran* (operation and parameters), *on which input*
    (source file and input hash), *producing what* (output), and *with which
    software* (engine version and timestamp). A dossier result may only claim a
    recalculation when it references one of these records.
    """

    execution_id: str
    source_file: str
    input_hash: str = ""
    operation: str
    parameters: dict[str, object] = Field(default_factory=dict)
    output: dict[str, object] = Field(default_factory=dict)
    execution_timestamp: str = ""
    software_version: str = ""
    execution_status: Literal["success", "failed", "skipped", "error"] = "success"
    limitations: str = ""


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
    category: VerificationCategory = "quantitative"
    comparison_id: str | None = None
    execution_id: str | None = Field(
        default=None,
        description="References an ExecutionRecord; required for a real recalculation.",
    )
    metric_definition: str = ""
    unit: str = ""
    denominator: str = ""
    population: str = ""
    inclusion_criteria: str = ""
    calculation_method: str = ""
    aggregation_level: str = ""
    confidence_interval: str = ""
    p_value: str = ""
    sample_size: str = ""
    statistical_model: str = ""
    associated_table_or_figure: str = ""
    comparability: ComparabilityStatus = "uncertain"
    comparability_reason: str = ""
    discrepancy_classification: Literal[
        "CONFIRMED_ERROR", "APPARENT_DISCREPANCY", "EXPLAINED_DIFFERENCE", "UNRESOLVED"
    ] = "UNRESOLVED"

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_status(cls, value: object) -> object:
        return _coerce_choice(value, _QUANT_STATUS_ALIASES, ("verified", "discrepancy", "not_reproducible"), default="not_reproducible")

    @field_validator("category", mode="before")
    @classmethod
    def _normalize_category(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _VERIFICATION_CATEGORY_ALIASES,
            ("structural", "quantitative", "methodological", "computational"),
            default="quantitative",
        )

    @field_validator("comparability", mode="before")
    @classmethod
    def _normalize_comparability(cls, value: object) -> object:
        return _coerce_choice(
            value,
            _COMPARABILITY_ALIASES,
            ("equivalent", "not_equivalent", "uncertain", "not_applicable"),
            default="uncertain",
        )


class DataCodeCheck(BaseModel):
    """Summary of what supplementary data/code was verified, failed, or could not run."""

    verified: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)
    could_not_run: list[str] = Field(default_factory=list)
    quantitative_checks: list[QuantitativeCheck] = Field(default_factory=list)
    execution_records: list[ExecutionRecord] = Field(default_factory=list)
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


class ReportedStatisticInput(BaseModel):
    """LLM-extracted inputs for a statistical recalculation; never the result.

    The model only transcribes what the paper literally declares (frequencies,
    denominators, published statistic and estimator). The deterministic engine
    recomputes the statistic from these inputs.
    """

    statistic: Literal["z", "chi2", "fisher"] = "z"
    published_value: float | None = None
    published_p: float | None = None
    estimator_declared: str = ""
    frequencies: list[float] = Field(default_factory=list)
    denominators: list[int] = Field(default_factory=list)
    # Reported standard errors, for papers that give ``mean +/- SE`` but no
    # denominator; the engine recomputes the difference Z from them.
    standard_errors: list[float] = Field(default_factory=list)
    evidence_quote: str = ""
    source_location: str = ""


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
    # Filled by the pipeline (never by the model): commit, UTC timestamp,
    # command, model and input hash that produced this dossier.
    generation_metadata: dict[str, object] = Field(default_factory=dict)
    # Agent layer (FASE 4): the validated plan, the tools that actually ran and
    # the tools that did not apply. Filled by the pipeline, never by the model.
    audit_plan: dict[str, object] | None = None
    tool_executions: list[dict[str, object]] = Field(default_factory=list)
    tools_not_applicable: list[dict[str, str]] = Field(default_factory=list)
    # Inputs the model transcribed from the paper for a deterministic
    # recalculation (frequencies, n, published statistic). The engine, not the
    # model, computes the result.
    reported_statistics: list[ReportedStatisticInput] = Field(default_factory=list)
    verification_register: VerificationRegister = Field(default_factory=VerificationRegister)
    metric_comparisons: list[MetricComparison] = Field(default_factory=list)
    sample_size_investigations: list[SampleSizeInvestigation] = Field(default_factory=list)
    economic_analysis: list[EconomicAnalysisItem] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    evidence_recovery: list[EvidenceRecovery] = Field(default_factory=list)
    indicators: DossierIndicators | None = None
    verification_levels: list[DataVerificationLevel] = Field(default_factory=list)
    sample_discrepancies: list[SampleDiscrepancyRecord] = Field(default_factory=list)
    claim_changelog: ClaimChangeLog | None = None
    recommendation_basis: list[str] = Field(default_factory=list)
    is_assisted_recommendation: bool = True
    recommendation_explanation: RecommendationExplanation | None = None
    correction_register: list[CorrectionRecord] = Field(default_factory=list)
    internal_contradictions: list[InternalContradiction] = Field(default_factory=list)
    context_coverage: ContextCoverageStats | None = None
    confidence_breakdown: ConfidenceBreakdown | None = None
    problem_classification: dict[str, list[str]] = Field(default_factory=dict)
    pre_publication_report: PrePublicationReport | None = None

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
    comparability_notes: list[str] = Field(default_factory=list)
    verification_overview: dict[str, int] = Field(default_factory=dict)
    finding_overview: dict[str, int] = Field(default_factory=dict)
    economic_analysis_notes: list[str] = Field(default_factory=list)

