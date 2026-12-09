"""Single decision policies shared by the verifier, the precision layer, and the dashboard.

Every module that classifies the same result must call these functions instead of
maintaining its own rules. Importing only ``models`` keeps this module free of
pipeline cycles.
"""

from __future__ import annotations

import re
from typing import Literal

from models import ClaimCheck, Citation, MetricComparison, QuantitativeCheck

GENERIC_METRIC_WORDS = {
    "the", "and", "for", "with", "from", "that", "this", "were", "was", "are",
    "participants", "participant", "subjects", "subject", "patients", "patient",
    "people", "percent", "percentage", "model", "models", "group", "groups",
    "study", "result", "results", "risk", "score", "reported", "showed", "show",
}

UNIT_PATTERNS = (
    ("percent", ("%", "percent", "percentage")),
    ("money", ("$", "usd", "dollar", "€", "eur")),
    ("time", ("year", "month", "day", "week", "hour")),
    ("statistic", ("chi2", "chi-square", "p=", "p <", "p<", "odds ratio", "or=", "hazard ratio", "hr=", "z =", "z=", "auc", "c statistic")),
    ("count", ("patient", "participant", "subject", "case", "control", "tumor", "gene", "sample", "individual", "allele", "cell", "cohort")),
)

COMPLEMENTARY_ROLES = {
    frozenset({"specificity", "false_positive_rate"}),
    frozenset({"sensitivity", "false_negative_rate"}),
    frozenset({"accuracy", "error_rate"}),
}

SUBPOPULATION_MARKERS = ("secondary", "subgroup", "subset", "among", "in patients with", "stage ", "stratum", "subcohort")


def metric_topic(text: str) -> set[str]:
    """Topic tokens for deciding whether two figures describe the same metric."""
    terms = {t for t in re.findall(r"[a-z]{4,}", (text or "").lower()) if t not in GENERIC_METRIC_WORDS}
    return {"reclassification" if t.startswith(("reclassif", "reclassi")) else t for t in terms}


def number_unit(context: str) -> str:
    """Coarse unit family of a number from its local context."""
    low = (context or "").lower()
    for unit, keys in UNIT_PATTERNS:
        if any(key in low for key in keys):
            return unit
    return "plain"


def number_role(context: str) -> str:
    """What a number measures (sensitivity, specificity, sample size, ...)."""
    low = (context or "").lower()
    if any(k in low for k in ("false positive", "false-positive", "controls scored positive", "1 - specificity", "1-specificity")):
        return "false_positive_rate"
    if "specificity" in low:
        return "specificity"
    if any(k in low for k in ("sensitivity", "true positive", "detected")):
        return "sensitivity"
    if any(k in low for k in ("miss rate", "false negative")):
        return "false_negative_rate"
    if "accuracy" in low:
        return "accuracy"
    if "error rate" in low:
        return "error_rate"
    if any(k in low for k in ("c statistic", "auc", "discrimination")):
        return "discrimination"
    if "median" in low and "survival" in low:
        return "survival"
    if any(k in low for k in ("mean age", "median age", "age at")):
        return "age"
    if any(k in low for k in ("p value", "p=", "p <", "p<")):
        return "p_value"
    if any(k in low for k in ("patient", "participant", "subject", "cohort", "sample size", "n=")):
        return "sample_size"
    return "other"


def roles_comparable(role_a: str, role_b: str) -> bool:
    """Only compare numbers that measure the same (or a complementary) quantity."""
    if role_a == role_b:
        return True
    if frozenset({role_a, role_b}) in COMPLEMENTARY_ROLES:
        return True
    return role_a == "other" or role_b == "other"


def contexts_comparable(
    summary_context: str,
    evidence_context: str,
    *,
    require_two_topics: bool = False,
    require_specific_role: bool = False,
    strict_same_role: bool = False,
) -> bool:
    """Same-magnitude gate shared by every numeric detector.

    Requires shared topic terms, compatible roles/units, and rejects a
    sub-population figure compared against a global statement.
    ``strict_same_role`` requires an identical, non-generic statistic on both
    sides (the strongest gate, used for bound-vs-result comparisons).
    """
    summary_topic = metric_topic(summary_context)
    shared = summary_topic & metric_topic(evidence_context)
    if not shared or (require_two_topics and len(shared) < 2):
        return False
    role_a = number_role(summary_context)
    role_b = number_role(evidence_context)
    if strict_same_role and (role_a != role_b or role_a == "other"):
        return False
    if require_specific_role and (role_a == "other" or role_b == "other"):
        return False
    if not roles_comparable(role_a, role_b):
        return False
    unit_a = number_unit(summary_context)
    unit_b = number_unit(evidence_context)
    if unit_a != unit_b and unit_a != "plain" and unit_b != "plain":
        return False
    if any(marker in evidence_context.lower() for marker in SUBPOPULATION_MARKERS) and not any(
        marker in summary_context.lower() for marker in SUBPOPULATION_MARKERS
    ):
        return False
    return True


ClaimVerdict = Literal["Verified", "Contradicted", "Cannot be assessed"]
ScientificStatus = Literal[
    "SUPPORTED",
    "PARTIALLY_SUPPORTED",
    "CONTRADICTED",
    "INSUFFICIENT_EVIDENCE",
    "NOT_ASSESSABLE",
]
QuantitativeOutcome = Literal[
    "consistent",
    "confirmed_discrepancy",
    "not_comparable",
    "insufficient_information",
    "not_performed",
    "execution_error",
]

QUANTITATIVE_OUTCOMES: tuple[str, ...] = (
    "consistent",
    "confirmed_discrepancy",
    "not_comparable",
    "insufficient_information",
    "not_performed",
    "execution_error",
)

FINAL_VERDICTS: tuple[str, ...] = ("Verified", "Contradicted", "Cannot be assessed")


# ---------------------------------------------------------------------------
# Claim / sub-claim aggregation (stage 5: claim verdict)
# ---------------------------------------------------------------------------


def aggregate_claim_verdict(check: ClaimCheck) -> tuple[ClaimVerdict, ScientificStatus, str]:
    """The single policy for composite claims.

    Returns ``(verdict, scientific_status, note)`` and never mutates evidence.
    Rules:

    - any sub-claim ``Contradicted`` -> ``Contradicted``;
    - every sub-claim ``Verified`` -> ``Verified``;
    - some verified, some pending -> ``Cannot be assessed`` + ``PARTIALLY_SUPPORTED``;
    - none verified -> ``Cannot be assessed`` + ``INSUFFICIENT_EVIDENCE``;
    - a claim already ``Contradicted`` or protected by the statistical guard is
      never upgraded.

    This guarantees that a composite claim is never ``Verified`` while a
    mandatory sub-claim remains ``Cannot be assessed``.
    """
    verdict: ClaimVerdict = check.verdict if check.verdict in FINAL_VERDICTS else "Cannot be assessed"  # type: ignore[assignment]
    status: ScientificStatus = check.scientific_status  # type: ignore[assignment]
    if not check.subclaims:
        return verdict, status, ""
    if check.non_significant_guard_triggered or verdict == "Contradicted":
        return verdict, status, ""

    sub_verdicts = [sub.verdict for sub in check.subclaims]
    if "Contradicted" in sub_verdicts:
        return "Contradicted", "CONTRADICTED", ""
    if all(sub_verdict == "Verified" for sub_verdict in sub_verdicts):
        return "Verified", "SUPPORTED", ""
    verified_count = sub_verdicts.count("Verified")
    if verified_count:
        return (
            "Cannot be assessed",
            "PARTIALLY_SUPPORTED",
            f"[Compuesta: {verified_count}/{len(sub_verdicts)} subafirmaciones verificadas; "
            "el veredicto principal no puede ser Verified mientras queden pendientes.]",
        )
    return (
        "Cannot be assessed",
        "INSUFFICIENT_EVIDENCE",
        "[Compuesta: ninguna subafirmación verificada.]",
    )


# ---------------------------------------------------------------------------
# Quantitative outcomes (single classification for register, findings, metrics)
# ---------------------------------------------------------------------------


def classify_metric_comparison(comparison: MetricComparison) -> tuple[QuantitativeOutcome, str]:
    """Classify one metric comparison. ``not_comparable`` is never a discrepancy."""
    if comparison.status == "consistent":
        return "consistent", "Los valores comparables coinciden."
    if comparison.comparability == "not_equivalent":
        return "not_comparable", comparison.comparability_reason or "Métricas no equivalentes."
    if comparison.status == "discrepancy":
        if comparison.comparability == "equivalent":
            return (
                "confirmed_discrepancy",
                comparison.explanation or "Discrepancia aritmética entre métricas equivalentes.",
            )
        if comparison.comparability == "uncertain":
            return (
                "insufficient_information",
                "Discrepancia declarada sin equivalencia métrica demostrada (definición, denominador, población o método incompletos).",
            )
        return "not_comparable", comparison.comparability_reason or "Métricas no comparables."
    if comparison.status == "inconclusive":
        return "insufficient_information", comparison.explanation or "Comparación no concluyente."
    if comparison.status == "not_comparable":
        return "not_comparable", comparison.comparability_reason or "Métricas no comparables."
    return "not_performed", ""


def classify_quantitative_check(
    check: QuantitativeCheck,
    *,
    linked_execution_id: str | None = None,
) -> tuple[QuantitativeOutcome, str]:
    """Classify one quantitative check against the canonical outcome set.

    ``verified`` means the presented value is consistent with its source, not
    that the paper's model was reproduced. Only checks with a linked execution
    record are described as recalculated.
    """
    if check.status == "not_reproducible":
        return "insufficient_information", "El chequeo no pudo reproducirse con los datos disponibles."
    if check.status == "discrepancy":
        if check.comparability == "not_equivalent":
            return "not_comparable", check.comparability_reason or "Métricas no equivalentes."
        if check.comparability == "uncertain":
            return "insufficient_information", "Discrepancia sin equivalencia métrica demostrada."
        return "confirmed_discrepancy", check.conclusion or "Discrepancia confirmada con métricas equivalentes."
    if check.status == "verified":
        if not check.recomputed_result.strip():
            return "not_performed", "Sin resultado recalculado."
        if linked_execution_id:
            return "consistent", f"Recalculado por el motor determinista ({linked_execution_id})."
        return "consistent", "Valor publicado consistente; no es un recálculo ejecutado."
    return "not_performed", ""


def summarize_quantitative_outcomes(outcomes: list[str]) -> dict[str, int]:
    """Count canonical outcomes, keeping every category (including zeros)."""
    counts = {name: 0 for name in QUANTITATIVE_OUTCOMES}
    for outcome in outcomes:
        if outcome in counts:
            counts[outcome] += 1
    return counts


# ---------------------------------------------------------------------------
# Reference stages (located -> literal -> grounded -> direct support)
# ---------------------------------------------------------------------------


def classify_reference(citation: Citation) -> dict[str, bool]:
    """Expose the reference stages separately; never collapse them into one flag."""
    return {
        "located": bool(citation.chunk_id),
        "literal_match": bool(citation.text_exists),
        "grounded": bool(citation.text_exists and citation.claim_relevant),
        "direct_support": bool(citation.claim_supported),
    }
