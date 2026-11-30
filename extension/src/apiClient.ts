/**
 * Klien HTTP (axios) untuk berkomunikasi dengan backend lokal Flask (http://127.0.0.1:5000).
 * 100% lokal — tidak pernah mengirim data ke server AI eksternal.
 */

import axios, { AxiosError, AxiosInstance } from 'axios';
import * as vscode from 'vscode';

export interface AttachedFileContext {
  fileName: string;
  relativePath: string;
  filePath: string;
  languageId?: string;
  content?: string;
}

export interface SelectedCodeSnippet {
  id: string;
  fileName: string;
  relativePath: string;
  filePath: string;
  languageId?: string;
  startLine: number;
  endLine: number;
  content: string;
}

export interface EditorDiagnosticItem {
  fileName: string;
  filePath?: string;
  line: number; // 1-based
  severity: 'error' | 'warning';
  message: string;
  source?: string;
}

export interface EditorContext {
  languageId?: string;
  fileName?: string;
  filePath?: string;
  workspacePath?: string;
  selectedText?: string;
  attachedFiles?: AttachedFileContext[];
  selectedSnippets?: SelectedCodeSnippet[];
  diagnostics?: EditorDiagnosticItem[];
}

export interface ImageAttachment {
  fileName: string;
  mimeType: string;
  dataBase64: string;
}

export interface BrainContextInfo {
  session_id: string;
  turns_count: number;
  last_language?: string | null;
  recent_files: string[];
  cache_mb: number;
  exceeds_threshold: boolean;
  threshold_mb: number;
}

export interface BrainStatsResponse {
  status: string;
  brain_dir: string;
  ocr_available: boolean;
  sessions_count: number;
  media_files_count: number;
  sessions_bytes: number;
  media_bytes: number;
  logs_bytes: number;
  index_db_bytes: number;
  cache_bytes: number;
  cache_mb: number;
  total_data_bytes: number;
  total_data_mb: number;
  threshold_mb: number;
  exceeds_threshold: boolean;
}

export interface BrainSessionItem {
  session_id: string;
  title: string;
  updated_at: string;
  last_language?: string | null;
  turns_count: number;
  images_count: number;
  size_bytes: number;
  media_bytes: number;
}

export interface OsInfoResponse {
  status: string;
  system: string;
  os_label: string;
  architecture: string;
  username: string;
  home_dir: string;
  current_dir?: string | null;
  drives: string[];
  standard_folders: Record<string, string>;
}

export interface OsBrowseResponse {
  status: string;
  os: OsInfoResponse;
  directory: {
    ok: boolean;
    path: string;
    name: string;
    parent_path: string;
    is_project: boolean;
    detected_projects: Array<{ name: string; path: string; project_type: string; language: string; marker_file: string }>;
  };
  indexed?: { files_scanned: number; symbols_indexed: number } | null;
  markdown: string;
}

export interface HealthResponse {
  status: string;
  service: string;
  offline_mode: boolean;
  external_ai_calls: boolean;
  uptime_seconds: number;
  nlp: {
    model_trained: boolean;
    trained_samples: number;
  };
  knowledge_base: {
    languages_count: number;
    entries_count: number;
    verified_entries_count?: number;
    templates_count: number;
  };
  local_index: {
    symbols_count: number;
    documents_count: number;
    changelog_count: number;
    deprecated_symbols_count: number;
    last_synced_at: string | null;
  };
  accuracy_engine?: {
    brain_mode: BrainMode;
    from_scratch_isolated: boolean;
    pending_candidates: number;
  };
  brain?: {
    brain_dir: string;
    sessions_count: number;
    media_files_count: number;
    cache_mb: number;
    exceeds_threshold: boolean;
    ocr_available: boolean;
  };
}

export interface SourceInfo {
  type: string;
  label: string;
  sdk_version?: string | null;
  score: number;
}

export interface DeprecatedWarning {
  symbol: string;
  replacement: string;
  source: string;
}

export interface ProposedChangeHint {
  suggested_file_name: string;
  explicit_target_file?: string | null;
  action_hint: 'create' | 'modify' | 'auto';
  replace_full?: boolean;
  language: string;
  active_file_path?: string | null;
}

export type EngineMode = 'auto' | 'classic' | 'hybrid_llm' | 'external_llm' | 'compare';
export type BrainMode = 'from_scratch' | 'local_llm';

export interface FeedbackResponse {
  status: string;
  ok: boolean;
  action?: string;
  candidate_id?: number | null;
  promoted?: boolean;
  blocked_self_poisoning?: boolean;
  message?: string;
  error?: string;
}

export interface EvalMetricsPayload {
  precision_at_1: number;
  recall_at_k: number;
  coverage: number;
  abstention_rate: number;
  abstain_accuracy: number;
  code_pass_rate: number;
  hallucination_rate: number;
  calibration_error: number;
  code_tested?: number;
  code_passed?: number;
}

export interface EvalRunResponse {
  status: string;
  ok: boolean;
  eval_id?: number;
  duration_ms?: number;
  total_cases: number;
  in_domain_cases?: number;
  should_abstain_cases?: number;
  verified_entries_count?: number;
  metrics: EvalMetricsPayload;
  per_language?: Record<string, { total: number; in_domain: number; correct_at_1: number; abstained: number; hallucinations: number; precision_at_1: number }>;
  failures?: Array<Record<string, unknown>>;
}

export interface EvalHistoryItem {
  id: number;
  run_at: string;
  total_cases: number;
  precision_at_1: number;
  recall_at_k: number;
  coverage: number;
  abstention_rate: number;
  abstain_accuracy: number;
  code_pass_rate: number;
  hallucination_rate: number;
  calibration_error: number;
  verified_entries_count: number;
  passed_gate: boolean;
  notes: string;
}

export interface MetricsDashboardResponse {
  status: string;
  brain_mode: BrainMode;
  verified_entries_count: number;
  total_entries_count: number;
  stale_entries_count: number;
  pending_candidates_count: number;
  quarantined_candidates_count: number;
  latest_eval: EvalHistoryItem | null;
  eval_history: EvalHistoryItem[];
  interaction_stats: {
    total_interactions: number;
    abstained_count: number;
    positive_feedback: number;
    negative_feedback: number;
    corrected_count: number;
  };
}

export interface PendingCandidateItem {
  id: number;
  status: string;
  language: string;
  intent: string;
  question: string;
  answer: string;
  code_snippet: string;
  verification_status: string;
  verification_log: string;
  user_confirmed: boolean;
  rejection_reason: string;
  created_at: string;
}

export interface ActiveLearningItem {
  query: string;
  language: string;
  intent: string;
  occurrences: number;
  abstain_hits: number;
  down_hits: number;
  avg_confidence: number;
  priority_score: number;
  reason: string;
}

export interface PendingQueueResponse {
  status: string;
  pending: PendingCandidateItem[];
  quarantined: PendingCandidateItem[];
  active_learning_queue: ActiveLearningItem[];
  total_pending: number;
}

export interface BrainModeResponse {
  status: string;
  mode: BrainMode;
  uses_pretrained_model: boolean;
  local_llm: { enabled: boolean; backend: string; model: string; url: string };
  isolation_guard: { mode: string; isolated: boolean; loaded_pretrained_modules?: string[] };
  notice: string;
  recommended_open_weight_models?: Array<{ backend: string; model: string; ram: string }>;
}

export interface LearningReportResponse {
  status: string;
  period_days: number;
  verified_entries_count: number;
  stale_entries_count: number;
  stale_entry_ids: string[];
  promoted_recent_count: number;
  quarantined_or_pending_recent_count: number;
  interaction_stats: MetricsDashboardResponse['interaction_stats'];
  accuracy_trend: string;
  eval_history: EvalHistoryItem[];
  pending_candidates: PendingCandidateItem[];
  quarantined_candidates: PendingCandidateItem[];
  active_learning_queue: ActiveLearningItem[];
  recent_events: Array<{ id: number; event_type: string; summary: string; created_at: string }>;
}

export interface AgentStepItem {
  step: number;
  tool?: string;
  action?: string;
  title: string;
  status: string;
  duration_ms: number;
  summary?: string;
  detail?: string;
}

export interface BrowserAuditReport {
  ok: boolean;
  run_id?: string;
  url: string;
  final_url?: string;
  title?: string;
  http_status?: number | null;
  load_ms?: number;
  browser_name?: string;
  headless?: boolean;
  captcha_detected?: boolean;
  captcha_reason?: string;
  console_errors?: Array<{ type: string; text: string }>;
  failed_requests?: Array<{ status: number | string; method: string; url: string }>;
  recommendations?: string[];
  recording_dir?: string;
  video_path?: string;
  screenshots?: string[];
  screenshot_data_url?: string;
  html_artifact_path?: string;
  error?: string;
}

export interface BrowserRecordingItem {
  session_id: string;
  run_id: string;
  dir_path: string;
  video_path: string;
  screenshots: string[];
  size_kb: number;
  updated_at: string;
}

export interface LocalProviderItem {
  id: string;
  name: string;
  base_url: string;
  running: boolean;
  models: string[];
  note: string;
}

export interface ChatFlags {
  engine_mode: EngineMode;
  engine_used: string;
  brain_mode?: BrainMode;
  online_docs_enabled: boolean;
  online_docs_used: boolean;
  error_analyzer_hit: boolean;
  ollama_model: string;
  classic_latency_ms?: number;
  latency_ms: number;
}

export interface CompareResult {
  option1_classic: {
    flag_label: string;
    latency_ms: number;
    answer: string;
    code: string;
    code_language: string;
    sources: SourceInfo[];
  };
  option2_ollama: {
    flag_label: string;
    available: boolean;
    latency_ms: number;
    model: string;
    answer: string;
    code: string;
    code_language: string;
    error: string;
  };
}

export interface ModelCatalogOption {
  id: string;
  label: string;
  size_label: string;
  tier_min: number;
  min_ram_gb?: number;
  min_vram_gb?: number;
  is_recommended: boolean;
  installed: boolean;
  supported: boolean;
  can_download: boolean;
  compatibility: 'optimal' | 'fast' | 'compatible' | 'heavy';
  compatibility_label: string;
  estimated_speed: string;
  best_for: string;
  pull_command: string;
}

export interface SystemSpecsResponse {
  status: string;
  hardware_fingerprint: string;
  cpu: { model: string; logical_cores: number; arch?: string; os?: string };
  ram: { total_gb: number; available_gb: number };
  gpu: {
    name: string;
    has_discrete_gpu: boolean;
    is_unified_memory?: boolean;
    vram_gb: number;
    accelerator: string;
  };
  ollama: {
    installed: boolean;
    binary_path: string;
    url: string;
    running: boolean;
    models: Array<{ name: string; size_gb: number }>;
  };
  recommendation: {
    tier_id: number;
    tier: string;
    recommended_model: string;
    alternatives: string[];
    pull_command: string;
    note: string;
    inference_profile?: { num_ctx: number; num_predict: number };
    supported_models?: ModelCatalogOption[];
    locked_models?: ModelCatalogOption[];
    model_catalog?: ModelCatalogOption[];
  };
}

export interface WebReference {
  source: string;
  domain: string;
  title: string;
  url: string;
  snippet: string;
  scraped: boolean;
}

export interface ProposedFileItem {
  file_name: string;
  target_path?: string;
  language: string;
  code: string;
  action_hint?: 'create' | 'modify' | 'auto';
  replace_full?: boolean;
}

export interface ChatResponse {
  status: string;
  interaction_id?: number;
  needs_clarification: boolean;
  abstained?: boolean;
  can_learn: boolean;
  can_save_to_kb?: boolean;
  verified_status?: 'verified' | 'unverified' | 'abstained';
  confidence?: number;
  brain_mode?: BrainMode;
  verification?: {
    code?: { status: string; tool: string; log: string };
    facts?: { status: string; verified_symbols?: string[]; deprecated_symbols?: Array<{ symbol: string; replacement: string }> };
  };
  answer: string;
  code: string;
  code_language: string;
  proposed_change?: ProposedChangeHint | null;
  proposed_changes?: ProposedFileItem[];
  brain_context?: BrainContextInfo;
  flags?: ChatFlags;
  comparison?: CompareResult | null;
  web_references?: WebReference[];
  browser_audit?: BrowserAuditReport | null;
  agent_steps?: AgentStepItem[];
  html_artifact_path?: string;
  sources: SourceInfo[];
  deprecated_warnings: DeprecatedWarning[];
  version_info?: {
    installed_sdk_version?: string | null;
    min_sdk_version?: string | null;
    compatible: boolean;
  };
  analysis: {
    language: string;
    language_confidence: number;
    language_source: string;
    intent: string;
    intent_confidence: number;
    topic: string;
    best_score: number;
  };
}

export interface ExecuteResponse {
  status: string;
  allowed: boolean;
  success: boolean;
  exit_code: number;
  stdout: string;
  stderr: string;
  command: string;
  cwd: string;
  duration_ms: number;
  requires_confirmation: boolean;
  error: string;
}

export interface LanguageItem {
  id: string;
  display_name: string;
  file_ext: string;
  run_cmd: string;
  project_cmd: string;
  entries_count: number;
  templates_count: number;
}

export interface TemplateItem {
  name: string;
  language: string;
  relative_path: string;
  description: string;
  variables: string[];
}

export interface SyncResponse {
  status: string;
  synced_at: string;
  synced_languages: Array<{
    language: string;
    tool_name: string;
    old_version: string | null;
    new_version: string;
    version_changed: boolean;
    symbols_indexed: number;
    files_scanned: number;
    notification: string;
  }>;
  skipped_languages: string[];
  documents_indexed: number;
  notifications: string[];
  stats: HealthResponse['local_index'];
}

export interface VersionsResponse {
  status: string;
  versions: Array<{
    language: string;
    tool_name: string;
    current_version: string;
    last_indexed_version: string | null;
    sdk_path: string;
    symbols_count: number;
    last_synced_at: string | null;
    needs_sync: boolean;
  }>;
  updates_pending: string[];
  stats: HealthResponse['local_index'];
}

export interface WhatsNewResponse {
  status: string;
  language_filter: string;
  changelog_entries: Array<{
    language: string;
    source_name: string;
    version: string;
    category: string;
    summary: string;
    file_path: string;
    detected_at: string;
  }>;
  deprecated_apis: Array<{
    symbol_name: string;
    kind: string;
    language: string;
    sdk_version: string;
    source_name: string;
    file_path: string;
    deprecated_replacement: string;
  }>;
  sync_history: Array<{
    language: string;
    old_version: string;
    new_version: string;
    new_symbols_count: number;
    message: string;
    created_at: string;
  }>;
}

export type ApiErrorCode = 'BACKEND_OFFLINE' | 'TIMEOUT' | 'HTTP_ERROR' | 'UNKNOWN';

export class BackendApiError extends Error {
  public readonly code: ApiErrorCode;
  public readonly httpStatus?: number;
  public readonly solution: string;

  constructor(code: ApiErrorCode, message: string, solution: string, httpStatus?: number) {
    super(message);
    this.name = 'BackendApiError';
    this.code = code;
    this.solution = solution;
    this.httpStatus = httpStatus;
  }
}

export class ApiClient {
  private authToken: string | null = process.env.ULA_API_TOKEN?.trim() || null;

  public setAuthToken(token: string | null): void {
    const cleaned = (token || '').trim();
    this.authToken = cleaned || null;
  }

  public getAuthToken(): string | null {
    return this.authToken;
  }

  private getClient(timeoutOverrideMs?: number): AxiosInstance {
    const config = vscode.workspace.getConfiguration('universalAssistant');
    const baseURL = config.get<string>('backendUrl', 'http://127.0.0.1:5000').replace(/\/+$/, '');
    const timeout = timeoutOverrideMs ?? config.get<number>('requestTimeoutMs', 15000);
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
    };
    if (this.authToken) {
      headers['X-ULA-Token'] = this.authToken;
    }
    return axios.create({
      baseURL,
      timeout,
      headers,
    });
  }

  private wrapError(err: unknown): never {
    if (axios.isAxiosError(err)) {
      const axErr = err as AxiosError<{ error?: string; solution?: string }>;
      if (axErr.code === 'ECONNREFUSED' || axErr.code === 'ENOTFOUND' || (!axErr.response && axErr.code !== 'ECONNABORTED')) {
        throw new BackendApiError(
          'BACKEND_OFFLINE',
          'Server backend Universal Local Assistant sedang tidak berjalan.',
          'Klik tombol "Start Server" atau jalankan perintah "Universal Assistant: Start Backend Server".'
        );
      }
      if (axErr.code === 'ECONNABORTED') {
        throw new BackendApiError(
          'TIMEOUT',
          'Permintaan ke backend melebihi batas waktu (timeout).',
          'Coba ulangi atau naikkan nilai universalAssistant.requestTimeoutMs di Settings.'
        );
      }
      const serverMsg = axErr.response?.data?.error || axErr.message;
      const serverSolution =
        axErr.response?.data?.solution || 'Periksa Output Channel "Universal Assistant" untuk detail.';
      throw new BackendApiError(
        'HTTP_ERROR',
        serverMsg,
        serverSolution,
        axErr.response?.status
      );
    }
    throw new BackendApiError(
      'UNKNOWN',
      err instanceof Error ? err.message : String(err),
      'Periksa log di Output Channel "Universal Assistant".'
    );
  }

  public async health(thresholdMb?: number): Promise<HealthResponse> {
    try {
      const res = await this.getClient(4000).get<HealthResponse>('/health', {
        params: thresholdMb ? { threshold_mb: thresholdMb } : undefined,
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async chat(
    message: string,
    context: EditorContext,
    overrideLanguage?: string | null,
    options?: {
      sessionId?: string;
      images?: ImageAttachment[];
      cacheThresholdMb?: number;
      engineMode?: EngineMode;
      onlineDocsEnabled?: boolean;
      ollamaModel?: string;
      ollamaUrl?: string;
      browserHeadless?: boolean;
      externalLlmUrl?: string;
      externalLlmModel?: string;
      externalLlmApiKey?: string;
    }
  ): Promise<ChatResponse> {
    try {
      const hasUrlOrAgent = /https?:\/\/|localhost:\d+|\/agent|\b(audit|analisis\s+web|cek\s+web|flutter\s+analyze|pytest)\b/i.test(message);
      const needsLongTimeout =
        options?.engineMode === 'auto' ||
        options?.engineMode === 'hybrid_llm' ||
        options?.engineMode === 'external_llm' ||
        options?.engineMode === 'compare' ||
        hasUrlOrAgent;
      const res = await this.getClient(needsLongTimeout ? 120000 : 35000).post<ChatResponse>('/chat', {
        message,
        context,
        language: overrideLanguage || undefined,
        session_id: options?.sessionId || 'default',
        images: options?.images && options.images.length > 0 ? options.images : undefined,
        cache_threshold_mb: options?.cacheThresholdMb,
        engine_mode: options?.engineMode || 'classic',
        online_docs_enabled: Boolean(options?.onlineDocsEnabled),
        ollama_model: options?.ollamaModel || 'qwen2.5-coder:1.5b',
        ollama_url: options?.ollamaUrl || undefined,
        browser_headless: options?.browserHeadless ?? false,
        external_llm_url: options?.externalLlmUrl || undefined,
        external_llm_model: options?.externalLlmModel || undefined,
        external_llm_api_key: options?.externalLlmApiKey || undefined,
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getBrowserRecordings(limit = 20): Promise<{
    recordings: BrowserRecordingItem[];
    capabilities: { local_browser_name: string; recordings_dir: string; artifacts_dir: string };
  }> {
    try {
      const res = await this.getClient(10000).get('/browser/recordings', { params: { limit } });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getLocalProviders(ollamaUrl?: string, customUrl?: string): Promise<LocalProviderItem[]> {
    try {
      const res = await this.getClient(8000).get<{ providers: LocalProviderItem[] }>('/providers/local', {
        params: {
          ollama_url: ollamaUrl || undefined,
          custom_url: customUrl || undefined,
        },
      });
      return res.data.providers || [];
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getSystemSpecs(ollamaUrl?: string): Promise<SystemSpecsResponse> {
    try {
      const res = await this.getClient(10000).get<SystemSpecsResponse>('/system/specs', {
        params: ollamaUrl ? { ollama_url: ollamaUrl } : undefined,
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getBrainStats(thresholdMb?: number): Promise<BrainStatsResponse> {
    try {
      const res = await this.getClient().get<BrainStatsResponse>('/brain/stats', {
        params: thresholdMb ? { threshold_mb: thresholdMb } : undefined,
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getBrainSessions(): Promise<BrainSessionItem[]> {
    try {
      const res = await this.getClient().get<{ sessions: BrainSessionItem[] }>('/brain/sessions');
      return res.data.sessions || [];
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async clearBrainCache(
    scope: 'media' | 'sessions' | 'logs' | 'all_cache',
    keepSessionId?: string
  ): Promise<{ freed_mb: number; removed_files: number; removed_sessions: number; stats_after: BrainStatsResponse }> {
    try {
      const res = await this.getClient().post('/brain/clear', {
        scope,
        keep_session_id: keepSessionId,
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async recordAcceptedFile(sessionId: string, filePath: string, mode: string): Promise<void> {
    try {
      await this.getClient(4000).post('/brain/record-accept', {
        session_id: sessionId,
        file_path: filePath,
        mode,
      });
    } catch {
      // Non-fatal: jangan ganggu UX accept bila pencatatan memori gagal sesaat
    }
  }

  public async getOsInfo(sessionId: string): Promise<OsInfoResponse> {
    try {
      const res = await this.getClient().get<OsInfoResponse>('/os/info', {
        params: { session_id: sessionId },
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async browseOsFolder(payload: {
    path: string;
    sessionId: string;
    workspacePath?: string;
    indexProject?: boolean;
  }): Promise<OsBrowseResponse> {
    try {
      const res = await this.getClient(45000).post<OsBrowseResponse>('/os/browse', {
        path: payload.path,
        session_id: payload.sessionId,
        workspacePath: payload.workspacePath,
        set_cwd: true,
        index_project: Boolean(payload.indexProject),
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async execute(payload: {
    action?: 'command' | 'run_file' | 'create_project';
    command?: string;
    filePath?: string;
    language?: string;
    projectName?: string;
    workspacePath?: string;
    confirmed?: boolean;
  }): Promise<ExecuteResponse> {
    try {
      const res = await this.getClient(60000).post<ExecuteResponse>('/execute', payload);
      return res.data;
    } catch (err) {
      if (axios.isAxiosError(err) && err.response?.data && typeof err.response.data === 'object') {
        return err.response.data as ExecuteResponse;
      }
      this.wrapError(err);
    }
  }

  public async learn(payload: {
    question: string;
    answer: string;
    language: string;
    intent: string;
    code_snippet?: string;
    keywords?: string[];
    tags?: string[];
  }): Promise<{ status: string; message: string; entry: { id: string } }> {
    try {
      const res = await this.getClient().post('/learn', payload);
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getLanguages(): Promise<LanguageItem[]> {
    try {
      const res = await this.getClient().get<{ languages: LanguageItem[] }>('/languages');
      return res.data.languages || [];
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getTemplates(language?: string): Promise<TemplateItem[]> {
    try {
      const res = await this.getClient().get<{ templates: TemplateItem[] }>('/templates', {
        params: language ? { language } : undefined,
      });
      return res.data.templates || [];
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async generateTemplate(
    template: string,
    variables: Record<string, string>,
    language?: string
  ): Promise<{ code: string; language: string; template_path: string }> {
    try {
      const res = await this.getClient().post('/generate', {
        template,
        variables,
        language,
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async syncKnowledge(options: {
    force?: boolean;
    workspacePath?: string;
  }): Promise<SyncResponse> {
    try {
      // Sync bisa memindai banyak file lokal -> beri timeout lebih lega (90 detik)
      const res = await this.getClient(90000).post<SyncResponse>('/sync', options);
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getVersions(): Promise<VersionsResponse> {
    try {
      const res = await this.getClient(20000).get<VersionsResponse>('/versions');
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getWhatsNew(language?: string): Promise<WhatsNewResponse> {
    try {
      const res = await this.getClient().get<WhatsNewResponse>('/whatsnew', {
        params: language ? { language } : undefined,
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async submitFeedback(payload: {
    action: 'up' | 'down' | 'correct' | 'confirm';
    interaction_id?: number;
    query?: string;
    corrected_answer?: string;
    corrected_code?: string;
    language?: string;
    intent?: string;
    auto_promote?: boolean;
  }): Promise<FeedbackResponse> {
    try {
      const res = await this.getClient(45000).post<FeedbackResponse>('/feedback', payload);
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async runEval(payload?: {
    language?: string;
    fit_calibrator?: boolean;
    notes?: string;
  }): Promise<EvalRunResponse> {
    try {
      const res = await this.getClient(90000).post<EvalRunResponse>('/eval', payload || {});
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getMetrics(runIfEmpty = true): Promise<MetricsDashboardResponse> {
    try {
      const res = await this.getClient(60000).get<MetricsDashboardResponse>('/metrics', {
        params: { run_if_empty: runIfEmpty ? '1' : '0' },
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async promoteCandidate(payload: {
    candidate_id?: number;
    candidate_ids?: number[];
    confirm?: boolean;
    reject?: boolean;
    reason?: string;
    allow_duplicate?: boolean;
  }): Promise<{ status: string; ok: boolean; promoted?: boolean; reason?: string; entry?: { id: string } }> {
    try {
      const res = await this.getClient(60000).post('/promote', payload);
      return res.data;
    } catch (err) {
      if (axios.isAxiosError(err) && err.response?.data && typeof err.response.data === 'object') {
        return err.response.data;
      }
      this.wrapError(err);
    }
  }

  public async getPending(status = 'pending'): Promise<PendingQueueResponse> {
    try {
      const res = await this.getClient().get<PendingQueueResponse>('/pending', {
        params: { status },
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getBrainMode(): Promise<BrainModeResponse> {
    try {
      const res = await this.getClient().get<BrainModeResponse>('/brain-mode');
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async setBrainMode(payload: {
    mode: BrainMode;
    backend?: 'ollama' | 'llama_cpp';
    model?: string;
    url?: string;
  }): Promise<BrainModeResponse> {
    try {
      const res = await this.getClient().post<BrainModeResponse>('/brain-mode', payload);
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async getLearningReport(days = 7): Promise<LearningReportResponse> {
    try {
      const res = await this.getClient().get<LearningReportResponse>('/learning-report', {
        params: { days },
      });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }

  public async pullRemoteKnowledge(
    remote = 'origin',
    branch = 'main'
  ): Promise<{
    status: string;
    ok: boolean;
    remote?: string;
    added_count: number;
    updated_count: number;
    added_ids: string[];
    updated_ids: string[];
    total_entries: number;
    latest_ci_run?: { run_at?: string; promoted_count?: number } | null;
    error?: string;
  }> {
    try {
      const res = await this.getClient(45000).post('/sync/pull-remote', { remote, branch });
      return res.data;
    } catch (err) {
      this.wrapError(err);
    }
  }
}

