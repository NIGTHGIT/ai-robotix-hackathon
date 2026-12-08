export interface Citation {
  chunk_id: string;
  source_file: string;
  location: string;
  evidence_quote: string;
  pdf_page?: number | null;
  printed_page?: string | null;
  paragraph?: string | null;
  figure_table?: string | null;
  sheet_or_cells?: string | null;
  line_start?: number | null;
  line_end?: number | null;
  why_relevant?: string | null;
  verified: boolean;
}

export interface SubClaimCheck {
  subclaim_id: string;
  text: string;
  verdict: "Verified" | "Contradicted" | "Cannot be assessed";
  rationale: string;
  citations: Citation[];
}

export interface ClaimCheck {
  claim_id?: string | null;
  claim_number: number;
  claim_text: string;
  verdict: "Verified" | "Contradicted" | "Cannot be assessed";
  rationale: string;
  subclaims?: SubClaimCheck[];
  citations: Citation[];
}

export interface QuantitativeCheck {
  claim_or_metric: string;
  data_used: string;
  procedure: string;
  recomputed_result: string;
  published_result: string;
  difference: string;
  conclusion: string;
  status: "verified" | "discrepancy" | "not_reproducible";
}

export interface InconsistencyItem {
  category: "confirmed_error" | "apparent_discrepancy" | "different_populations" | "insufficient_info";
  description: string;
  evidence_source: string;
  locations: string[];
  explanation: string;
  severity: "high" | "medium" | "low";
  confidence: "High" | "Medium" | "Low";
}

export interface ReviewDossier {
  paper_id: string;
  summary: string;
  main_claims: string[];
  evidence_check: ClaimCheck[];
  data_and_code_check: {
    verified: string[];
    failed: string[];
    could_not_run: string[];
    quantitative_checks?: QuantitativeCheck[];
    reproducible_with_available_data?: string[];
    missing_for_full_reproduction?: string[];
  };
  reporting_gaps: {
    documented_problems: string[];
    possible_inconsistencies?: InconsistencyItem[];
    missing_information: string[];
    experimental_design_limitations?: string[];
  };
  questions_for_authors: string[];
  recommendation: "Accept" | "Minor revision" | "Major revision" | "Reject";
  confidence: "High" | "Medium" | "Low";
  recommendation_rationale: string;
  strengths?: string[];
  weaknesses?: string[];
  audit_limitations?: string[];
  /** "contingency" marks a technical failure: never render its recommendation as a verdict. */
  audit_status?: "complete" | "contingency";
  indicators?: {
    total_claims: number;
    supported_claims: number;
    partially_supported_claims: number;
    contradicted_claims: number;
    insufficient_evidence_claims: number;
    not_assessable_claims: number;
    total_references: number;
    located_references: number;
    verified_references: number;
    directly_supporting_claims: number;
  } | null;
  verification_levels?: Array<{
    level: string;
    label: string;
    performed: boolean;
    data_used: string;
    method: string;
    status: string;
    individual_data_available: boolean;
  }>;
}

export interface EvidenceChunk {
  chunk_id: string;
  paper_id: string;
  source_file: string;
  source_type: string;
  page?: number | null;
  printed_page?: string | null;
  section: string;
  line_start?: number | null;
  line_end?: number | null;
  text: string;
}

export interface PerPaperStat {
  elapsed_seconds?: number;
  wall_time_seconds?: number;
  retry_wait_seconds?: number;
  retries?: number;
  rate_limit_429_count?: number;
  input_tokens?: number;
  output_tokens?: number;
  cost_usd?: number;
  model?: string;
  fallback_used?: boolean;
  status?: "ok" | "contingency";
  error_cause?: string | null;
  repaired_on_retry?: boolean;
  omitted_chunks?: number;
  verified_citations?: number;
  total_citations?: number;
  grounding_rate?: number | null;
  claim_metrics?: {
    total: number;
    verified: number;
    partially_supported: number;
    contradicted: number;
    cannot_be_assessed: number;
  };
  evidence_validation?: Record<string, number>;
  verification_levels?: Record<string, { performed: boolean; status: string }>;
}

export interface RunMetrics {
  mode?: string;
  provider?: string | null;
  model?: string | null;
  concurrency?: number;
  papers_count?: number;
  papers_completed?: number;
  papers_failed?: number;
  cache_hits?: number;
  elapsed_seconds?: number;
  wall_time_seconds?: number;
  retry_wait_seconds?: number;
  total_retries?: number;
  rate_limit_429_count?: number;
  per_paper_seconds?: Record<string, number>;
  per_paper?: Record<string, PerPaperStat>;
  input_tokens?: number;
  output_tokens?: number;
  cost_usd?: number;
  grounding_stats?: Record<string, { total_citations: number; verified_citations: number; grounding_rate: number | null }>;
  claim_metrics?: {
    total: number;
    verified: number;
    partially_supported: number;
    contradicted: number;
    cannot_be_assessed: number;
  };
  evidence_validation?: Record<string, number>;
  verification_level_metrics?: Record<string, { papers_with_level: number; performed: number; not_performed: number }>;
}

export interface HistoryRun {
  run_id: string;
  created_at: number;
  source: string;
  mode: string;
  title: string;
  papers_count: number;
  papers_completed?: number;
  papers_failed?: number;
  paper_ids: string[];
  elapsed_seconds: number;
  cost_usd: number;
  input_tokens?: number;
  output_tokens?: number;
  status?: "running" | "completed" | "failed";
  stage?: string;
  progress_pct?: number;
  paper_statuses?: Record<string, string>;
  updated_at?: number;
  last_error?: string | null;
}

export interface CollectionSummary {
  collection_name?: string;
  papers_reviewed?: string[];
  conflicting_findings?: string[];
  shared_data_studies?: string[];
  further_evidence_needed?: string[];
  overall_notes?: string;
}

export interface DashboardData {
  run_id?: string;
  metrics: RunMetrics;
  run_stats?: RunMetrics;
  collection_summary: CollectionSummary;
  papers: ReviewDossier[];
  has_api_key: boolean;
  active_provider?: string;
  active_model?: string;
}

export interface PaperMeta {
  paper_id: string;
  title?: string | null;
  doi?: string | null;
}

export type ToastKind = "info" | "success" | "error";
export type OnToast = (msg: string, kind?: ToastKind) => void;

export interface WarningCode {
  code: string;
  params?: Record<string, string | number>;
}

export interface ScannedPaper {
  id: string;
  short_title: string;
  valid: boolean;
  counts: { paper: number; supplement: number; data: number; code: number; documentation: number };
  total_bytes: number;
  files: { path: string; type: string; bytes: number }[];
  warnings: string[];
  warning_codes?: WarningCode[];
}

export interface ScanResult {
  session: string;
  collection_metadata: { files: string[]; dois: string[]; preview: string };
  papers: ScannedPaper[];
  total_files: number;
  total_bytes: number;
  valid_papers: number;
  has_wrapper: boolean;
}

export interface RunStatus {
  running: boolean;
  source: string;
  mode: string;
  stage: string;
  status_message?: string;
  current_paper: string | null;
  completed_papers: number;
  total_papers: number;
  progress_pct: number;
  elapsed_seconds: number;
  paper_statuses: Record<string, string>;
  last_error: string | null;
  last_run_id?: string | null;
}

