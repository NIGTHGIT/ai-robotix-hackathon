# Run details (latest completed run: 2026-12-08)

- **Run ID:** `20261208-015832_1681fc`
- **Mode / Model:** `openai:gpt-4.1-mini` (fallback used: `False`)
- **Provider:** OpenAI
- **Pricing assumption (estimated USD):** `$0.40 / 1M` input tokens, `$1.60 / 1M` output tokens
- **Wall-clock collection time:** **84.65 s**
- **Sum of per-paper times:** **389.244 s** (papers processed concurrently)
- **Papers completed:** **5 / 5** (technical failures: **0**)
- **Verified citations:** **26 / 50** (**52.0%**)
- **Estimated API cost:** **$0.088690**
- **Prohibited assessment sources in indexed chunks:** **0**

| Paper | Status | Time (s) | Input tokens | Output tokens | Cost USD (estimated) | Verified / Total citations |
| :--- | :---: | ---: | ---: | ---: | ---: | :---: |
| `01_Meigs_2008_Type_2_Diabetes` | ok | 76.435 | 22,881 | 5,016 | $0.017178 | 1/9 |
| `02_Cohen_2018_CancerSEEK` | ok | 84.442 | 24,775 | 5,995 | $0.019502 | 11/12 |
| `03_Strittmatter_1993_APOE_Alzheimers` | ok | 71.977 | 17,099 | 5,504 | $0.015646 | 3/12 |
| `04_Parsons_2008_Glioblastoma` | ok | 78.091 | 22,598 | 5,494 | $0.017830 | 5/9 |
| `05_Mathys_2019_Alzheimers_Single_Cell` | ok | 78.299 | 24,229 | 5,527 | $0.018535 | 6/8 |
| **Total** | **5/5** | **84.65 wall** | **111,582** | **27,536** | **$0.088690** | **26/50** |

This completed run used filename and document-title screening for corrections, errata, reanalyses, peer reviews, commentaries, and retractions. Indexed chunks were checked; none contained prohibited assessment sources. The paper folders supplied data tables but no analysis scripts, so computational reproduction through author-supplied code was unavailable.

The local synthetic benchmark evaluated six generated documents across five disciplines and eight adversarial cases. It passed 8/8 adversarial checks; citation precision was 1.00, recall 0.8889, F1 0.9412, and page accuracy 0.8571. These controlled checks do not establish end-to-end review quality on real papers.

After this completed run, the verifier gained deterministic relocation for exact quotes assigned to the wrong chunk, plus reconstruction of ellipsized quotes only when all text fragments occur in sequence on one unique source page. Four focused tests and the synthetic benchmark pass with this change. A subsequent live run did not produce a completed record after more than ten minutes and was stopped; its final quality and provider-billed cost are unknown. Therefore the 52.0% citation rate above does not measure the latest verifier changes.

Real-paper citation verification remains a critical weakness. In the completed run, 24 of 50 citations failed grounding. The dossier should be treated as an assistant to expert review, not as a reliable automated verdict, until repeated evaluation shows materially stronger exact-source traceability.
