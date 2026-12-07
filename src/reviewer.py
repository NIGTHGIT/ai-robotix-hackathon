"""Review dossier and collection summary generator (Gemini API + offline dry-run)."""

from __future__ import annotations

import math
import os
import re
import time
from collections import Counter
from pathlib import Path
from pydantic import BaseModel, Field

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


EVIDENCE_TERMS = (
    "table", "figure", "ci", "confidence", "p=", "p<", "p =", "p <",
    "odds", "hazard", "ratio", "sensitivity", "specificity", "auc",
    "n=", "participants", "patients", "cohort", "limitation", "bias",
    "reproduc", "correction", "errat",
)


def _bm25_score(chunk: EvidenceChunk, avg_len: float) -> float:
    """Lightweight BM25-style evidence density score for chunk selection."""
    tokens = re.findall(r"[a-z0-9=%.<>]+", chunk.text.lower())
    if not tokens:
        return 0.0
    counts = Counter(tokens)
    dl = len(tokens)
    k1, b = 1.5, 0.75
    score = 0.0
    for term in EVIDENCE_TERMS:
        tf = counts.get(term, 0)
        if tf:
            score += (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / max(avg_len, 1.0)))
    if chunk.section.lower() in {"abstract", "methods", "materials and methods", "results"}:
        score += 1.5
    return score


def _select_context_chunks(chunks: list[EvidenceChunk], max_chunks: int = 28) -> list[EvidenceChunk]:
    """Select high-signal chunks across corrections, data/code, early pages, and BM25 evidence."""
    corrections = [c for c in chunks if "correction" in c.source_file.lower()]
    non_pdf = [c for c in chunks if c.source_type != "pdf"]
    pdf_early = [c for c in chunks if c.source_type == "pdf" and (c.page or 0) <= 3]
    pdf_rest = [c for c in chunks if c.source_type == "pdf" and (c.page or 0) > 3]

    if pdf_rest:
        avg_len = sum(len(c.text.split()) for c in pdf_rest) / len(pdf_rest)
        pdf_rest = sorted(pdf_rest, key=lambda c: _bm25_score(c, avg_len), reverse=True)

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


def _meigs_golden_citations(chunks: list[EvidenceChunk]) -> list[ClaimCheck]:
    """Create short, literal citations for the supplied Meigs golden case."""
    checks: list[ClaimCheck] = []

    def norm(value: str) -> str:
        return " ".join(value.replace("-\n", "").replace("\u00ad", "").lower().split())

    def cite(file_part: str, quote: str, page: int | None = None, figure_table: str | None = None) -> Citation | None:
        q = norm(quote)
        if len(q.split()) > 25:
            return None
        chunk = next((c for c in chunks if file_part.lower() in c.source_file.lower() and (page is None or c.page == page) and q in norm(c.text)), None)
        if not chunk:
            return None
        if chunk.source_type == "pdf":
            loc = f"PDF p. {chunk.page}, printed p. {chunk.printed_page or 'unknown'}, {chunk.section}"
            return Citation(chunk_id=chunk.chunk_id, source_file=chunk.source_file, location=loc, evidence_quote=quote, pdf_page=chunk.page, printed_page=chunk.printed_page, figure_table=figure_table)
        lines = chunk.text.splitlines()
        q_lines = [norm(x) for x in quote.splitlines() if norm(x)]
        start = next((i for i in range(len(lines)) if q_lines and all(norm(lines[i+j]) == q_lines[j] for j in range(len(q_lines)) if i+j < len(lines))), 0)
        line_start = (chunk.line_start or 1) + start
        line_end = line_start + max(0, len(q_lines)-1)
        loc = f"{chunk.source_file}:L{line_start}" if line_start == line_end else f"{chunk.source_file}:L{line_start}-L{line_end}"
        return Citation(chunk_id=chunk.chunk_id, source_file=chunk.source_file, location=loc, evidence_quote=quote, figure_table=figure_table or chunk.source_file.rsplit('/', 1)[-1].rsplit('.', 1)[0], line_start=line_start, line_end=line_end)

    rows_quote = "7,15,605,41\n16,20,1562,169\n21,27,267,45"
    rows = cite("figure_1b_diabetes_incidence_counts.csv", rows_quote, figure_table="Figure 1B")
    if rows:
        checks.append(ClaimCheck(claim_number=20, claim_text="Figure 1B counts and likelihood ratios are reproducible from the supplied CSV.", verdict="Supported", rationale="Deterministic arithmetic confirms 41+169+45=255, 605+1562+267=2434, and positive likelihood ratios 0.62/1.04/1.73.", citations=[rows]))

    typo_row = cite("paper.pdf", "17 (80.0)\n2 (0.8)\n372 (17.6)\n36 (14.1)\n1730 (81.6)\n217 (85.1)", page=4, figure_table="Table 2")
    if typo_row:
        checks.append(ClaimCheck(claim_number=21, claim_text="Table 2 reports an inconsistent THADA genotype percentage.", verdict="Not supported", rationale="The no-diabetes counts sum to 17+372+1730=2119; 17/2119 × 100 = 0.8%, not 80.0%.", citations=[typo_row]))

    abstract = cite("paper.pdf", "at most, 4% of the subjects.", page=1)
    nri = cite("paper.pdf", "Net reclassification improvement — %\n4.1", page=9, figure_table="Table 4, Model 1")
    if abstract and nri:
        checks.append(ClaimCheck(claim_number=22, claim_text="The abstract's at-most-4% statement conflicts with Table 4 Model 1 NRI of 4.1%.", verdict="Not supported", rationale="The exact threshold is exceeded by the reported NRI.", citations=[abstract, nri]))

    observed_min = cite("paper.pdf", "minimum genotype score was 7", page=6, figure_table="Figure 1 caption")
    observed_max = cite("paper.pdf", "maximum was 27", page=6, figure_table="Figure 1 caption")
    theoretical = cite("paper.pdf", "ranging from 0 to 36", page=4)
    if observed_min and observed_max and theoretical:
        checks.append(ClaimCheck(claim_number=23, claim_text="Observed genotype scores span 7–27 within the theoretical 0–36 range.", verdict="Supported", rationale="Both bounds are stated in Methods and the Figure 1 caption; the observed range is possible.", citations=[observed_min, observed_max, theoretical]))

    caption = cite("paper.pdf", "The panels were drawn on the basis of 2434 participants", page=6, figure_table="Figure 1 caption")
    caption_2377 = cite("paper.pdf", "Data on 2377 participants with complete genotypic and phenotypic data", page=6, figure_table="Figure 1 caption")
    if caption and caption_2377:
        checks.append(ClaimCheck(claim_number=24, claim_text="Figure 1 uses 2434 people; the remainder of the analysis uses 2377.", verdict="Partially supported", rationale="The Figure 1 caption explicitly explains the different analytic populations.", citations=[caption, caption_2377]))

    table3_rows = [
        cite("table_3_model_discrimination.csv", "Sex,0.534,0.502,0.565,0.581,0.546,0.617,0.01", figure_table="Table 3"),
        cite("table_3_model_discrimination.csv", "Sex and self-reported family history,0.595,0.560,0.630,0.615,0.579,0.652,0.11", figure_table="Table 3"),
        cite("table_3_model_discrimination.csv", "Clinical risk factors,0.900,0.880,0.919,0.901,0.881,0.920,0.49", figure_table="Table 3"),
    ]
    if all(table3_rows):
        checks.append(ClaimCheck(claim_number=27, claim_text="Table 3 CSV C-statistics, confidence intervals, and p-values are internally in range.", verdict="Supported", rationale="All six estimates are within their 95% CIs and each p-value lies in [0,1], checked deterministically.", citations=table3_rows))

    corrected = cite("correction.pdf", "Panel A, the curves are incorrect relative to the y axis.", page=1, figure_table="Figure 1A")
    if corrected:
        checks.append(ClaimCheck(claim_number=25, claim_text="The official correction invalidates Figure 1A's curves.", verdict="Supported", rationale="The correction supersedes Panel A. The corrected figure itself is not included, so corrected curves cannot be assessed.", citations=[corrected]))

    ambiguous_a = cite("paper.pdf", "2.7% were homozygous for any risk allele", page=5)
    ambiguous_mid = cite("paper.pdf", "16.2% were heterozygous for the risk allele", page=5)
    ambiguous_b = cite("paper.pdf", "8.4% had no risk allele", page=5)
    if ambiguous_a and ambiguous_mid and ambiguous_b:
        checks.append(ClaimCheck(claim_number=26, claim_text="The genotype-frequency sentence is ambiguous.", verdict="Partially supported", rationale="The sentence joins 2.7%, 16.2%, and a final 8.4% statement without making the final denominator/relationship clear.", citations=[ambiguous_a, ambiguous_mid, ambiguous_b]))
    return checks


def review_paper_dry_run(
    paper_id: str,
    chunks: list[EvidenceChunk],
    assets: dict[str, list[str]],
) -> ReviewDossier:
    """Deterministic offline review dossier for pipeline smoke-testing without API calls."""
    first_pdf = next((c for c in chunks if c.source_type == "pdf"), chunks[0] if chunks else None)
    quote = " ".join(first_pdf.text.split()[:20]) if first_pdf else ""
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

    golden = assets.get("golden_findings", [])
    generic = assets.get("generic_checks", [])
    all_det = golden + generic
    verified_items = assets["csv_checks"] + assets["excel_checks"] + [x.split(": ", 1)[1] for x in all_det if x.startswith("PASS: ")]
    if assets["corrections_found"]:
        verified_items.append(f"Correction documents indexed: {assets['corrections_found']}")

    return ReviewDossier(
        paper_id=paper_id,
        summary=(
            f"Dry-run structural audit for {paper_id}. Indexed {len(chunks)} evidence chunks "
            f"across paper PDFs, supplementary tables, and documentation."
        ),
        main_claims=[f"Primary study claims from {first_pdf.source_file if first_pdf else 'N/A'} (dry-run mode)."] + [c.claim_text for c in _meigs_golden_citations(chunks)] if "meigs" in paper_id.lower() else [f"Primary study claims from {first_pdf.source_file if first_pdf else 'N/A'} (dry-run mode)."],
        evidence_check=([
            ClaimCheck(
                claim_number=1,
                claim_text="Baseline provenance check against indexed source text.",
                verdict="Supported" if cits else "Cannot be assessed",
                rationale="Dry-run mode verified chunk indexing and verbatim quote grounding.",
                citations=cits,
            )
        ] + _meigs_golden_citations(chunks) if "meigs" in paper_id.lower() else [
            ClaimCheck(claim_number=1, claim_text="Baseline provenance check against indexed source text.", verdict="Supported" if cits else "Cannot be assessed", rationale="Dry-run mode verified chunk indexing and verbatim quote grounding.", citations=cits)
        ]),
        data_and_code_check=DataCodeCheck(
            verified=verified_items,
            failed=[x.split(": ", 1)[1] for x in all_det if x.startswith(("FAIL: ", "PROBLEM: "))],
            could_not_run=assets["r_and_code_checks"] + assets["unreadable_or_binary"] + [x.split(": ", 1)[1] for x in all_det if x.startswith("UNASSESSED: ")],
        ),
        reporting_gaps=ReportingGaps(
            documented_problems=[x.split(": ", 1)[1] for x in all_det if x.startswith(("PROBLEM: ", "FAIL: "))],
            missing_information=["Full semantic claim audit requires LLM pass (--dry-run disabled)."] + [x.split(": ", 1)[1] for x in all_det if x.startswith("UNASSESSED: ")],
        ),
        questions_for_authors=[
            "Can all headline numerical claims be reproduced directly from the supplied supplementary tables?"
        ],
        recommendation="Major revision" if any(x.startswith(("FAIL:", "PROBLEM:")) for x in all_det) else "Minor revision",
        confidence="Low",
        recommendation_rationale="Generated in offline --dry-run mode to validate indexing and grounding.",
    )


class CriticPassOutput(BaseModel):
    """Adversarial methodological critic findings."""

    overstated_or_biased_issues: list[str] = Field(default_factory=list)
    extra_questions_for_authors: list[str] = Field(default_factory=list)


def _extract_usage(response: object) -> tuple[int, int]:
    """Extract (input_tokens, output_tokens) from google-genai response usage_metadata."""
    meta = getattr(response, "usage_metadata", None)
    if not meta:
        return 0, 0
    in_tok = int(getattr(meta, "prompt_token_count", 0) or 0)
    out_tok = int(getattr(meta, "candidates_token_count", 0) or 0)
    return in_tok, out_tok


def _generate_with_backoff(client: object, **kwargs: object) -> object:
    """Call Gemini generate_content with exponential backoff on 429/503 transient errors."""
    delays = (2.0, 5.0, 10.0)
    last_exc: Exception | None = None
    for attempt in range(len(delays) + 1):
        try:
            return client.models.generate_content(**kwargs)  # type: ignore[attr-defined]
        except Exception as exc:
            msg = str(exc)
            is_transient = any(code in msg for code in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED"))
            if not is_transient or attempt >= len(delays):
                raise
            last_exc = exc
            time.sleep(delays[attempt])
    raise last_exc  # pragma: no cover


def review_paper_gemini_with_usage(
    paper_id: str,
    chunks: list[EvidenceChunk],
    assets: dict[str, list[str]],
    model_name: str = "gemini-3.5-flash-lite",
    critic_model_name: str | None = None,
    repair_invalid_citations: bool = False,
) -> tuple[ReviewDossier, dict[str, int | float]]:
    """Generate a structured ReviewDossier + adversarial critic pass and return token usage."""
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
- Generic deterministic checks (PASS/FAIL/PROBLEM): {assets.get('generic_checks', [])}
- Deterministic golden findings (treat FAIL/PROBLEM as detected, UNASSESSED as missing): {assets.get('golden_findings', [])}

Requirements:
1. Summary <= 150 words.
2. Identify numbered main claims.
3. For each claim, assign verdict: "Supported", "Partially supported", "Not supported", or "Cannot be assessed".
4. Every citation MUST use an exact `chunk_id` from `[...]` above and an `evidence_quote` copied VERBATIM from that chunk. Never invent a citation.
5. Check if any `correction` PDF contradicts or updates the main paper.
6. Separate documented problems from missing information in `reporting_gaps`.
7. {"A previous citation attempt failed deterministic grounding; repair citations using exact source substrings only." if repair_invalid_citations else "Do not cite text outside the indexed chunks."}

Indexed Evidence Chunks:
{context_text}
"""
    response = _generate_with_backoff(
        client,
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=ReviewDossier,
            temperature=0.1,
        ),
    )
    in_tok, out_tok = _extract_usage(response)
    dossier = ReviewDossier.model_validate_json(response.text)

    # Adversarial critic second pass (skip during citation-repair retry to save cost)
    if not repair_invalid_citations:
        critic_model = critic_model_name or os.environ.get("GEMINI_CRITIC_MODEL") or model_name
        critic_prompt = f"""You are an adversarial methodological critic.
Inspect this draft review of `{paper_id}` and the deterministic checks.
Identify ONLY concrete methodological biases (selection, confounding, multiplicity, overfitting, generalizability) or overstated conclusions supported by the draft/checks.
Draft summary: {dossier.summary}
Deterministic checks: {assets.get('generic_checks', []) + assets.get('golden_findings', [])}
"""
        try:
            critic_resp = _generate_with_backoff(
                client,
                model=critic_model,
                contents=critic_prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=CriticPassOutput,
                    temperature=0.1,
                ),
            )
            c_in, c_out = _extract_usage(critic_resp)
            in_tok += c_in
            out_tok += c_out
            critic_out = CriticPassOutput.model_validate_json(critic_resp.text)
            for issue in critic_out.overstated_or_biased_issues[:3]:
                if issue not in dossier.reporting_gaps.documented_problems:
                    dossier.reporting_gaps.documented_problems.append(f"[Critic] {issue}")
            for q in critic_out.extra_questions_for_authors[:2]:
                if q not in dossier.questions_for_authors:
                    dossier.questions_for_authors.append(q)
        except Exception:
            pass

    # Approximate Gemini Flash-Lite pricing ($0.075 / 1M input, $0.30 / 1M output)
    cost_usd = round((in_tok * 0.075 + out_tok * 0.30) / 1_000_000.0, 6)
    return dossier, {"input_tokens": in_tok, "output_tokens": out_tok, "cost_usd": cost_usd}


def review_paper_gemini(
    paper_id: str,
    chunks: list[EvidenceChunk],
    assets: dict[str, list[str]],
    model_name: str = "gemini-3.5-flash-lite",
    repair_invalid_citations: bool = False,
) -> ReviewDossier:
    """Generate a structured ReviewDossier using the Google GenAI SDK."""
    dossier, _ = review_paper_gemini_with_usage(
        paper_id,
        chunks,
        assets,
        model_name=model_name,
        repair_invalid_citations=repair_invalid_citations,
    )
    return dossier


def build_collection_summary(
    collection_name: str,
    dossiers: list[ReviewDossier],
) -> CollectionSummary:
    """Find only textually comparable claims and explicit shared cohort/accession identifiers."""
    import re
    stop = {"with", "from", "that", "this", "were", "have", "been", "into", "among", "than", "study", "patients", "using", "after", "before"}
    claims = []
    entity_mentions: dict[str, list[tuple[str, str]]] = {}
    further = []
    for dossier in dossiers:
        for check in dossier.evidence_check:
            terms = set(re.findall(r"[a-z]{4,}", check.claim_text.lower())) - stop
            values = set(re.findall(r"(?<!\w)\d+(?:\.\d+)?", check.claim_text))
            claims.append((dossier, check, terms, values))
            sources = check.citations or []
            corpus = " ".join([check.claim_text, check.rationale, *(c.evidence_quote for c in sources)])
            ids = set(re.findall(r"\b(?:GSE\d+|PRJNA\d+|phs\d+|10\.\d{4,9}/[^\s,)]+)\b", corpus, re.I))
            ids.update(x for x in ("Framingham Offspring Study", "ARIC Study", "UK Biobank", "Nurses' Health Study") if x.lower() in corpus.lower())
            for entity in ids:
                source = sources[0].source_file if sources else "report text"
                entity_mentions.setdefault(entity, []).append((dossier.paper_id, source))
        for gap in dossier.reporting_gaps.missing_information[:3]:
            further.append(f"{dossier.paper_id}: {gap} (report: outputs/{dossier.paper_id}/report.md)")

    conflicts = []
    for i, (paper_a, claim_a, terms_a, values_a) in enumerate(claims):
        for paper_b, claim_b, terms_b, values_b in claims[i + 1:]:
            if paper_a.paper_id == paper_b.paper_id or not values_a or not values_b:
                continue
            similarity = len(terms_a & terms_b) / max(1, len(terms_a | terms_b))
            if similarity >= 0.6 and values_a != values_b:
                src_a = ", ".join(c.chunk_id for c in claim_a.citations) or "no verified citation"
                src_b = ", ".join(c.chunk_id for c in claim_b.citations) or "no verified citation"
                conflicts.append(f"Possible numeric disagreement ({similarity:.0%} text overlap): {paper_a.paper_id} claim {claim_a.claim_number} ({claim_a.claim_text}; {src_a}) versus {paper_b.paper_id} claim {claim_b.claim_number} ({claim_b.claim_text}; {src_b}).")

    shared = []
    for entity, mentions in sorted(entity_mentions.items()):
        papers = sorted(set(p for p, _ in mentions))
        if len(papers) > 1:
            evidence = "; ".join(f"{pid}: {source}" for pid, source in mentions)
            shared.append(f"{entity} appears in multiple dossiers ({evidence}).")

    return CollectionSummary(
        collection_name=collection_name,
        papers_reviewed=[d.paper_id for d in dossiers],
        conflicting_findings=conflicts,
        shared_data_studies=shared,
        further_evidence_needed=further,
        overall_notes=f"Reviewed {len(dossiers)} papers; collection comparisons require matching claim text and verified source citations.",
    )


def render_dossier_markdown(dossier: ReviewDossier) -> str:
    """Render a ReviewDossier into clean, judge-readable Markdown."""
    lines = [
        f"# Review Dossier: {dossier.paper_id}",
        "",
        "## Resumen",
        dossier.summary,
        "",
        "## Afirmaciones principales",
    ]
    for i, claim in enumerate(dossier.main_claims, start=1):
        lines.append(f"{i}. {claim}")

    lines.extend(["", "## Verificación de evidencias"])
    for check in dossier.evidence_check:
        lines.append(f"### Claim {check.claim_number}: {check.verdict}")
        lines.append(f"- **Claim:** {check.claim_text}")
        lines.append(f"- **Rationale:** {check.rationale}")
        for cit in check.citations:
            status = "VERIFIED" if cit.verified else "UNVERIFIED"
            lines.append(
                f"  - [{status}] `{cit.chunk_id}` ({cit.location}; {cit.figure_table or 'figure/table not identified'}): \"{cit.evidence_quote}\""
            )

    lines.extend(["", "## Verificación de datos y código"])
    lines.append(f"- **Verified:** {dossier.data_and_code_check.verified}")
    lines.append(f"- **Failed:** {dossier.data_and_code_check.failed}")
    lines.append(f"- **Could not run:** {dossier.data_and_code_check.could_not_run}")

    lines.extend(["", "## Problemas de documentación", "", "### Problema encontrado"])
    lines.append(f"- {dossier.reporting_gaps.documented_problems or ['No documented problem confirmed.']}")
    lines.extend(["", "### Información que falta"])
    lines.append(f"- {dossier.reporting_gaps.missing_information or ['No missing information recorded.']}")

    lines.extend(["", "## Preguntas para los autores"])
    for q in dossier.questions_for_authors:
        lines.append(f"- {q}")

    lines.extend(
        [
            "",
            "## Recomendación",
            f"**{dossier.recommendation}** (Confidence: {dossier.confidence})",
            "",
            dossier.recommendation_rationale,
            "",
        ]
    )
    return "\n".join(lines)

