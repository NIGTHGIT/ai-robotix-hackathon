"""Compare baseline and PaperAudit dossier collections without model calls.

The baseline and current dossier JSON schemas differ. This module normalizes
their claims and findings, pairs records within the same paper using lexical
and numeric overlap, and emits an inspectable report. Pairing scores are
heuristics for review; they never change verdicts or certify equivalence.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any


_TOKEN_RE = re.compile(r"[a-z]+(?:['’][a-z]+)?|\d+(?:[.,]\d+)*(?:e[+−-]?\d+)?%?", re.IGNORECASE)
_NUMBER_RE = re.compile(r"(?<![a-z])\d+(?:[.,]\d+)*(?:e[+−-]?\d+)?%?", re.IGNORECASE)
_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "between", "by", "compared",
    "for", "from", "had", "has", "have", "in", "into", "is", "it", "its", "of", "on",
    "or", "the", "their", "there", "these", "this", "those", "to", "was", "were", "with",
    "after", "before", "during", "each", "study", "reported", "result", "results", "paper",
    "el", "la", "los", "las", "de", "del", "y", "en", "por", "para", "con", "que", "un",
    "una", "unos", "unas", "fue", "son", "se", "al", "como", "sus", "entre", "sobre",
}
_VERDICT_ALIASES = {
    "verified": "verified",
    "supported": "verified",
    "partially supported": "partially_supported",
    "partially_supported": "partially_supported",
    "contradicted": "contradicted",
    "cannot be assessed": "cannot_be_assessed",
    "cannot_be_assessed": "cannot_be_assessed",
    "not assessable": "cannot_be_assessed",
    "not_assessable": "cannot_be_assessed",
}
_VERDICT_LABELS = {
    "verified": "Verified",
    "partially_supported": "Partially supported",
    "contradicted": "Contradicted",
    "cannot_be_assessed": "Cannot be assessed",
    "": "Unknown",
}


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value


def _paper_dossiers(root: Path) -> dict[str, tuple[Path, dict[str, Any]]]:
    """Load one dossier per immediate child folder, keyed by article folder."""
    if not root.is_dir():
        raise FileNotFoundError(f"Dossier directory does not exist: {root}")
    dossiers: dict[str, tuple[Path, dict[str, Any]]] = {}
    for path in sorted(root.glob("*/dossier.json")):
        dossiers[path.parent.name] = (path, _read_json(path))
    if not dossiers:
        raise FileNotFoundError(f"No */dossier.json files found under {root}")
    return dossiers


def _claim_records(dossier: dict[str, Any], *, baseline: bool) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if baseline:
        source = dossier.get("main_claims", [])
        for index, claim in enumerate(source, 1):
            if not isinstance(claim, dict):
                continue
            citations = claim.get("citations", []) or []
            records.append(
                {
                    "id": str(claim.get("claim_id") or f"C{index}"),
                    "text": str(claim.get("text") or claim.get("claim_text") or ""),
                    "verdict": _canonical_verdict(claim.get("verdict")),
                    "scientific_status": "",
                    "citation_count": len(citations),
                    "verified_citation_count": sum(
                        1 for citation in citations if citation.get("verified") is True
                    ),
                    "source": "baseline",
                }
            )
        return records

    for index, claim in enumerate(dossier.get("evidence_check", []) or [], 1):
        if not isinstance(claim, dict):
            continue
        citations = claim.get("citations", []) or []
        records.append(
            {
                "id": str(claim.get("claim_id") or f"C{index}"),
                "text": str(claim.get("claim_text") or claim.get("text") or ""),
                "verdict": _canonical_verdict(claim.get("verdict")),
                "scientific_status": str(claim.get("scientific_status") or ""),
                "citation_count": len(citations),
                "verified_citation_count": sum(
                    1 for citation in citations if citation.get("verified") is True
                ),
                "source": "system",
            }
        )
    return records


def _canonical_verdict(value: Any) -> str:
    raw = re.sub(r"\s+", " ", str(value or "").strip().lower())
    return _VERDICT_ALIASES.get(raw, "")


def _tokens(text: str) -> set[str]:
    return {
        token.lower().replace(",", ".").replace("−", "-")
        for token in _TOKEN_RE.findall(text or "")
        if token.lower() not in _STOP_WORDS
    }


def _numbers(text: str) -> set[str]:
    values: set[str] = set()
    for raw in _NUMBER_RE.findall(text or ""):
        value = raw.lower().replace(",", ".").replace("−", "-")
        if value.endswith("%"):
            value = value[:-1] + "%"
        values.add(value)
    return values


def _overlap(left: str, right: str) -> tuple[float, float, float]:
    left_tokens, right_tokens = _tokens(left), _tokens(right)
    token_score = (
        len(left_tokens & right_tokens) / len(left_tokens | right_tokens)
        if left_tokens | right_tokens
        else 0.0
    )
    left_numbers, right_numbers = _numbers(left), _numbers(right)
    number_score = (
        len(left_numbers & right_numbers) / len(left_numbers | right_numbers)
        if left_numbers | right_numbers
        else 0.0
    )
    if not left_numbers and not right_numbers:
        score = token_score
    else:
        score = 0.58 * token_score + 0.42 * number_score
        if left_numbers and right_numbers and not left_numbers.intersection(right_numbers):
            score *= 0.65
    return score, token_score, number_score


def _pair_records(
    baseline: list[dict[str, Any]],
    system: list[dict[str, Any]],
    *,
    threshold: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    pairs: list[tuple[float, float, float, int, int]] = []
    for base_index, base in enumerate(baseline):
        for system_index, current in enumerate(system):
            score, token_score, number_score = _overlap(base["text"], current["text"])
            pairs.append((score, token_score, number_score, base_index, system_index))
    pairs.sort(reverse=True)

    assigned_baseline: set[int] = set()
    assigned_system: set[int] = set()
    matches: dict[int, dict[str, Any]] = {}
    best_candidates: dict[int, tuple[float, float, float, int]] = {}
    for score, token_score, number_score, base_index, system_index in pairs:
        if base_index not in best_candidates:
            best_candidates[base_index] = (score, token_score, number_score, system_index)
    for score, token_score, number_score, base_index, system_index in pairs:
        if score < threshold:
            break
        if base_index in assigned_baseline or system_index in assigned_system:
            continue
        base, current = baseline[base_index], system[system_index]
        base_verdict, system_verdict = base["verdict"], current["verdict"]
        if base_verdict == system_verdict:
            verdict_comparison = "same"
        elif base_verdict == "cannot_be_assessed" and system_verdict == "verified":
            verdict_comparison = "system_more_confident_than_baseline"
        elif base_verdict == "verified" and system_verdict == "cannot_be_assessed":
            verdict_comparison = "system_less_confident_than_baseline"
        else:
            verdict_comparison = "different"
        matches[base_index] = {
            "baseline": base,
            "system": current,
            "match_score": round(score, 3),
            "term_overlap": round(token_score, 3),
            "numeric_overlap": round(number_score, 3),
            "verdict_comparison": verdict_comparison,
        }
        assigned_baseline.add(base_index)
        assigned_system.add(system_index)

    rows = [
        matches.get(
            index,
            {
                "baseline": claim,
                "system": None,
                "match_score": 0.0,
                "term_overlap": 0.0,
                "numeric_overlap": 0.0,
                "verdict_comparison": "missing_from_system",
                "closest_candidate": (
                    {
                        "record": system[best_candidates[index][3]],
                        "match_score": round(best_candidates[index][0], 3),
                        "term_overlap": round(best_candidates[index][1], 3),
                        "numeric_overlap": round(best_candidates[index][2], 3),
                    }
                    if index in best_candidates
                    else None
                ),
            },
        )
        for index, claim in enumerate(baseline)
    ]
    unmatched_system = [
        claim for index, claim in enumerate(system) if index not in assigned_system
    ]
    return rows, unmatched_system


def _finding_records(dossier: dict[str, Any], *, baseline: bool) -> list[dict[str, Any]]:
    records = []
    for index, finding in enumerate(dossier.get("findings", []) or [], 1):
        if baseline:
            statement = finding.get("description") or finding.get("statement") or ""
            kind = finding.get("type") or finding.get("finding_type") or ""
        else:
            statement = finding.get("statement") or finding.get("description") or ""
            kind = finding.get("finding_type") or finding.get("type") or ""
        records.append(
            {
                "id": str(finding.get("finding_id") or f"F{index}"),
                "type": str(kind),
                "severity": str(finding.get("severity") or "unknown").lower(),
                "text": str(statement),
                "verdict": "",
            }
        )
    # Older OpenCode dossiers put many concrete issues only in reporting_gaps,
    # while newer dossiers also represent them in the findings register. Include
    # both vocabularies so the comparison does not silently undercount coverage.
    # Keep the section name in each record so reviewers can see what was paired.
    gaps = dossier.get("reporting_gaps") or {}
    gap_fields = (
        ("errors", "documented_problems") if baseline else ("documented_problems", "errors"),
        ("possible_inconsistencies",),
    )
    for field_aliases in gap_fields:
        for field in field_aliases:
            values = gaps.get(field) or []
            for gap in values:
                if isinstance(gap, str):
                    statement = gap
                    kind = field
                    severity = "unknown"
                    gap_id = ""
                elif isinstance(gap, dict):
                    statement = (
                        gap.get("description") or gap.get("statement") or gap.get("text")
                        or gap.get("issue") or gap.get("gap") or gap.get("explanation") or ""
                    )
                    kind = str(gap.get("type") or gap.get("finding_type") or field)
                    severity = str(gap.get("severity") or "unknown").lower()
                    gap_id = str(gap.get("finding_id") or gap.get("id") or "")
                else:
                    continue
                if statement:
                    records.append({
                        "id": gap_id or f"G{len(records) + 1}",
                        "type": f"reporting_gap:{kind}",
                        "severity": severity,
                        "text": str(statement),
                        "verdict": "",
                    })
            # Prefer the first present alias for this semantic field.
            if any(gaps.get(name) for name in field_aliases):
                break
    return records


def _compare_paper(
    paper_id: str,
    baseline_dossier: dict[str, Any],
    system_dossier: dict[str, Any],
    *,
    match_threshold: float,
) -> dict[str, Any]:
    base_claims = _claim_records(baseline_dossier, baseline=True)
    system_claims = _claim_records(system_dossier, baseline=False)
    claim_matches, extra_system_claims = _pair_records(
        base_claims, system_claims, threshold=match_threshold
    )
    base_findings = _finding_records(baseline_dossier, baseline=True)
    system_findings = _finding_records(system_dossier, baseline=False)
    finding_matches, extra_system_findings = _pair_records(
        base_findings, system_findings, threshold=match_threshold
    )
    verdict_counts = Counter(claim["verdict"] or "unknown" for claim in system_claims)
    base_verdict_counts = Counter(claim["verdict"] or "unknown" for claim in base_claims)
    return {
        "paper_id": paper_id,
        "summary": {
            "baseline_claim_count": len(base_claims),
            "system_claim_count": len(system_claims),
            "baseline_finding_count": len(base_findings),
            "system_finding_count": len(system_findings),
            "baseline_verdict_counts": dict(base_verdict_counts),
            "system_verdict_counts": dict(verdict_counts),
            "baseline_recommendation": baseline_dossier.get("recommendation", ""),
            "system_recommendation": system_dossier.get("recommendation", ""),
            "baseline_confidence": baseline_dossier.get("confidence", ""),
            "system_confidence": system_dossier.get("confidence", ""),
            "system_prepublication_passed": (
                (system_dossier.get("pre_publication_report") or {}).get("passed")
            ),
            "system_internal_contradictions": len(system_dossier.get("internal_contradictions", []) or []),
        },
        "claim_matches": claim_matches,
        "unmatched_system_claims": extra_system_claims,
        "finding_matches": finding_matches,
        "unmatched_system_findings": extra_system_findings,
    }


def compare_collections(
    baseline_root: Path,
    system_root: Path,
    *,
    match_threshold: float = 0.12,
) -> dict[str, Any]:
    """Compare dossiers by identical paper-folder name and preserve unmatched IDs."""
    baseline = _paper_dossiers(baseline_root)
    system = _paper_dossiers(system_root)
    common_ids = sorted(baseline.keys() & system.keys())
    baseline_only = sorted(baseline.keys() - system.keys())
    system_only = sorted(system.keys() - baseline.keys())
    papers = {
        paper_id: _compare_paper(
            paper_id,
            baseline[paper_id][1],
            system[paper_id][1],
            match_threshold=match_threshold,
        )
        for paper_id in common_ids
    }
    baseline_claims = sum(paper["summary"]["baseline_claim_count"] for paper in papers.values())
    matched_claims = sum(
        1 for paper in papers.values()
        for row in paper["claim_matches"]
        if row["system"] is not None
    )
    verdict_mismatches = sum(
        1 for paper in papers.values()
        for row in paper["claim_matches"]
        if row["system"] is not None and row["verdict_comparison"] != "same"
    )
    baseline_findings = sum(paper["summary"]["baseline_finding_count"] for paper in papers.values())
    matched_findings = sum(
        1 for paper in papers.values()
        for row in paper["finding_matches"]
        if row["system"] is not None
    )
    run_metrics_path = system_root / "run_metrics.json"
    system_run = None
    if run_metrics_path.is_file():
        raw_metrics = _read_json(run_metrics_path)
        system_run = {
            key: raw_metrics.get(key)
            for key in (
                "mode", "model", "run_kind", "papers_count", "papers_completed", "papers_failed",
                "total_llm_calls", "input_tokens", "output_tokens", "cost_usd",
                "max_run_cost_usd", "elapsed_seconds", "total_retries", "citation_validation",
                "consistency_validation", "pre_publication_passed",
            )
            if key in raw_metrics
        }
    return {
        "comparison_method": {
            "paper_pairing": "exact paper-folder name",
            "claim_and_finding_pairing": "one-to-one lexical/numeric overlap heuristic",
            "match_threshold": match_threshold,
            "warning": "Scores suggest candidates for human review; they do not prove semantic equivalence.",
        },
        "summary": {
            "baseline_papers": len(baseline),
            "system_papers": len(system),
            "compared_papers": len(common_ids),
            "baseline_only_papers": baseline_only,
            "system_only_papers": system_only,
            "baseline_claims": baseline_claims,
            "matched_baseline_claims": matched_claims,
            "claim_coverage": round(matched_claims / baseline_claims, 4) if baseline_claims else 0.0,
            "matched_claim_verdict_mismatches": verdict_mismatches,
            "baseline_findings": baseline_findings,
            "matched_baseline_findings": matched_findings,
            "finding_coverage": round(matched_findings / baseline_findings, 4) if baseline_findings else 0.0,
        },
        "system_run": system_run,
        "papers": papers,
    }


def _md_escape(value: Any) -> str:
    text = str(value or "").replace("|", "\\|").replace("\n", " ").strip()
    if len(text) > 500:
        return text[:497].rstrip() + "..."
    return text


def render_markdown(report: dict[str, Any]) -> str:
    """Render a human-reviewable comparison without claiming heuristic matches are proof."""
    summary = report["summary"]
    lines = [
        "# Baseline comparison",
        "",
        "Paper pairing uses exact folder IDs. Claim/finding pairings use one-to-one lexical and numeric overlap; heuristic matches are candidates only and do not prove semantic equivalence.",
        "",
        f"- Papers compared: {summary['compared_papers']} / baseline {summary['baseline_papers']} / system {summary['system_papers']}",
        f"- Baseline claims matched: {summary['matched_baseline_claims']} / {summary['baseline_claims']} ({summary['claim_coverage']:.1%})",
        f"- Matched claims with a verdict difference: {summary['matched_claim_verdict_mismatches']}",
        f"- Baseline findings matched: {summary['matched_baseline_findings']} / {summary['baseline_findings']} ({summary['finding_coverage']:.1%})",
        "",
    ]
    if report.get("system_run"):
        run = report["system_run"]
        lines.extend(
            [
                "## System run metadata",
                "",
                f"Mode/model: {_md_escape(run.get('mode') or run.get('model'))}; papers completed: {_md_escape(run.get('papers_completed'))}/{_md_escape(run.get('papers_count'))}; failures: {_md_escape(run.get('papers_failed'))}; LLM calls: {_md_escape(run.get('total_llm_calls'))}; cost: ${float(run.get('cost_usd') or 0):.5f} / ${float(run.get('max_run_cost_usd') or 0):.2f} budget; elapsed: {_md_escape(run.get('elapsed_seconds'))} s.",
                "",
            ]
        )
    for paper_id, paper in report["papers"].items():
        stats = paper["summary"]
        lines.extend(
            [
                f"## {paper_id}",
                "",
                f"Claims: baseline {stats['baseline_claim_count']}, system {stats['system_claim_count']}; findings: baseline {stats['baseline_finding_count']}, system {stats['system_finding_count']}; recommendation: {_md_escape(stats['baseline_recommendation'])} / {_md_escape(stats['system_recommendation'])}.",
                "",
                "### Claims",
                "",
                "| Baseline claim | Baseline verdict | System match | System verdict | Score | Assessment |",
                "|---|---|---|---|---:|---|",
            ]
        )
        for row in paper["claim_matches"]:
            base, current = row["baseline"], row["system"]
            lines.append(
                "| "
                + " | ".join(
                    _md_escape(value)
                    for value in (
                        f"{base['id']}: {base['text']}",
                        _VERDICT_LABELS.get(base['verdict'], base['verdict']),
                        (
                            f"{current['id']}: {current['text']}"
                            if current
                            else (
                                f"Weak candidate {row['closest_candidate']['record']['id']}: "
                                f"{row['closest_candidate']['record']['text']}"
                                if row.get("closest_candidate")
                                else "No candidate"
                            )
                        ),
                        (
                            _VERDICT_LABELS.get(current['verdict'], current['verdict'])
                            if current
                            else (
                                "Candidate: "
                                + _VERDICT_LABELS.get(
                                    row['closest_candidate']['record']['verdict'],
                                    row['closest_candidate']['record']['verdict'],
                                )
                                if row.get("closest_candidate")
                                else "—"
                            )
                        ),
                        f"{row['match_score']:.3f}",
                        row["verdict_comparison"] if current else "manual review; below threshold",
                    )
                )
                + " |"
            )
        lines.extend(["", "### Unmatched system claims", ""])
        if paper["unmatched_system_claims"]:
            lines.extend(f"- {claim['id']} ({_VERDICT_LABELS.get(claim['verdict'], claim['verdict'])}): {_md_escape(claim['text'])}" for claim in paper["unmatched_system_claims"])
        else:
            lines.append("- None")
        lines.extend(["", "### Findings", "", "| Baseline finding | Severity | System match | Severity | Score |", "|---|---|---|---|---:|"])
        for row in paper["finding_matches"]:
            base, current = row["baseline"], row["system"]
            lines.append(
                "| "
                + " | ".join(
                    _md_escape(value)
                    for value in (
                        f"{base['type']}: {base['text']}",
                        base['severity'],
                        f"{current['type']}: {current['text']}" if current else "Missing",
                        current['severity'] if current else "—",
                        f"{row['match_score']:.3f}",
                    )
                )
                + " |"
            )
        lines.extend(["", "### Unmatched system findings", ""])
        if paper["unmatched_system_findings"]:
            lines.extend(f"- {finding['type']} ({finding['severity']}): {_md_escape(finding['text'])}" for finding in paper["unmatched_system_findings"])
        else:
            lines.append("- None")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path, help="Baseline collection root")
    parser.add_argument("--system", required=True, type=Path, help="System output/history root")
    parser.add_argument("--markdown-out", required=True, type=Path, help="Markdown report path")
    parser.add_argument("--json-out", type=Path, help="Optional machine-readable report path")
    parser.add_argument("--match-threshold", type=float, default=0.12)
    args = parser.parse_args()
    report = compare_collections(
        args.baseline.resolve(), args.system.resolve(), match_threshold=args.match_threshold
    )
    args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
    args.markdown_out.write_text(render_markdown(report), encoding="utf-8")
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"Markdown: {args.markdown_out.resolve()}")
    if args.json_out:
        print(f"JSON: {args.json_out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
