# Run details (measured 2026-12-07)

- **Environment**: Python 3.13.5 virtual environment installed from `requirements.txt` (`google-genai` 3.7.0, `pydantic`, `pymupdf`, `openpyxl`, `xlrd`, `pytest`).
- **Tests**: `pytest -v` -> **6 passed in 2.03 s** (citation grounding, approximate-quote rejection, Meigs 2008 golden checks, broken-paper fallback, generic CSV/CI/chi-square & code sandbox checks, summary 150-word clamp & disk hash cache).
- **Provider & Model**: Google Gemini (`gemini-3.5-flash-lite` via `google-genai`, configurable via `GEMINI_MODEL` / `GEMINI_CRITIC_MODEL`, with web search disabled).
- **Full Live Collection Run** (`python src/main.py --collection data --out outputs --no-cache`):
  - **Papers reviewed**: 5 (`AI_Robotix_Hackathon_Papers`)
  - **Total elapsed time**: **30.44 s** (async concurrent execution across all 5 papers, including adversarial critic pass)
  - **Per-paper timings**: Meigs 2008 (`15.32 s`), Cohen 2018 (`12.66 s`), Strittmatter 1993 (`9.76 s`), Parsons 2008 (`13.52 s`), Mathys 2019 (`30.42 s`)
  - **Measured tokens**: `70,641` input tokens, `7,905` output tokens
  - **Measured cost**: **\$0.007669** per 5-paper collection
  - **Citation grounding rate**: **100%** (`15/15` verified citations across all 5 papers, `0` fabricated citations)
  - **Disk cache**: enabled by default in `outputs/.cache/` so unchanged papers re-run in `~0 s` at `\$0.00` cost.
