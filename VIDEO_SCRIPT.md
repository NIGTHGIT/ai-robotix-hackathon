# Demo video script (3–4 minutes)

**0:00–0:35 — Problem.** Papers distribute evidence across a PDF, ordinary supplementary files, tables, and code. PaperAudit must expose when a conclusion cannot be reproduced and make each citation checkable.

**0:35–1:20 — Architecture.** Show recursive file discovery, PDF page/chunk IDs, CSV line ranges, Pydantic dossiers, deterministic arithmetic, and the literal-substring citation gate. Emphasize that unverified quotes are removed and their claims downgraded.

**1:20–2:25 — Meigs demo.** Run `make run COLLECTION=./collection`. Open the dossier and show the Table 2 `17 (80.0)` issue; abstract “at most 4%” versus 4.1% in Table 4; 2434 versus 2377 with the figure-caption explanation; and the 0–36 theoretical versus 7–27 observed score range. Show 255/2434 totals and recalculated likelihood ratios 0.62/1.04/1.73 from the supplied CSV.

**2:25–2:55 — Uncertainty.** Show one claim that can be checked against the supplied paper and data, then show a separate claim about unavailable individual-level data or an absent supplement as `Cannot be assessed`. Use only permitted source files and do not rely on corrections, reanalyses, peer reviews, commentaries, or retraction notices.

**2:55–3:35 — Anti-hallucination and failure.** Change a source quote by one word, rerun the verifier, and show it is dropped. Read `FAILURE.md`: approximate matching accepted a fabricated near-quote; strict normalized substring matching fixed it. Explain that supplied scripts are inspected but not executed because the runner does not isolate untrusted code. Close with current limits: missing code or individual data means complete reanalysis is impossible.
