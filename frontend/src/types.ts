export interface Citation {
  chunk_id: string;
  source_file: string;
  location: string;
  evidence_quote: string;
  pdf_page?: number | null;
  printed_page?: string | null;
  figure_table?: string | null;
  line_start?: number | null;
  line_end?: number | null;
  verified: boolean;
}

export interface ClaimCheck {
  claim_number: number;
  claim_text: string;
  verdict: "Supported" | "Partially supported" | "Not supported" | "Cannot be assessed";
  rationale: string;
  citations: Citation[];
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
  };
  reporting_gaps: {
    documented_problems: string[];
    missing_information: string[];
  };
  questions_for_authors: string[];
  recommendation: "Accept" | "Minor revision" | "Major revision" | "Reject";
  confidence: "High" | "Medium" | "Low";
  recommendation_rationale: string;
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
  grounding_rate?: number;
}

export interface RunMetrics {
  mode?: string;
  provider?: string | null;
  model?: string | null;
  concurrency?: number;
  papers_count?: number;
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
  grounding_stats?: Record<string, { total_citations: number; verified_citations: number; grounding_rate: number }>;
}

export interface HistoryRun {
  run_id: string;
  created_at: number;
  source: string;
  mode: string;
  title: string;
  papers_count: number;
  paper_ids: string[];
  elapsed_seconds: number;
  cost_usd: number;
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

