export interface MTTRKpi {
    sev1_hours: number;
    sev2_hours: number;
    sev1_breaches: number;
    sev2_breaches: number;
}

export interface ReopenRateKpi {
    rate_pct: number;
    reopened_count: number;
    resolved_count: number;
}

export interface TestPassRateKpi {
  final_pass_rate_pct: number;
  first_attempt_pass_rate_pct: number;
  total_executed_tests: number;
}
export interface FlakinessKpi {
  execution_flaky_rate_pct: number;
  flaky_executions_count: number;
  quarantine_candidates_count: number;
}
export interface EscapeRateKpi {
  rate_pct: number;
  escaped_count: number;
  total_defects: number;
}
export interface OpenDefectsKpi {
  total_open: number;
}
export interface DashboardKPIsResponse {
  window_days: number;
  kpis: {
    mttr: MTTRKpi;
    reopen_rate: ReopenRateKpi;
    test_pass_rate: TestPassRateKpi;
    flakiness: FlakinessKpi;
    escape_rate: EscapeRateKpi;
    open_defects: OpenDefectsKpi;
  };
}
export interface HeatmapResponse {
  modules: string[];
  severities: string[];
  matrix: Record<string, Record<string, number>>;
}
export interface QuarantineCandidate {
  scenario_id: string;
  scenario_title: string;
  module_name: string;
  owner_team: string;
  total_runs: number;
  flaky_runs: number;
  flakiness_pct: number;
  recommendation: string;
}

export interface BoardTicket {
  id: string;
  external_key: string;
  title: string;
  severity: string;
  status: string;
  found_in: string;
  module_name: string;
  // Link da parte do sistema na ferramenta (ex.: o épico), quando houver
  module_url: string | null;
  // Display name da ferramenta de origem ("Jira", "GitHub", "Azure DevOps", "Trello", ...)
  provider: string;
  project: string | null;
  issue_type: "Bug" | "Story" | "Task" | "Other";
  assignee: string | null;
  raw_status: string | null;
  source_url: string | null;
  labels: string[];
  created_at: string;
  // Apagado na ferramenta ou fora do filtro da conexão: continua visível, fora das métricas
  removed_at_source: boolean;
}
export type CanonicalStatus = "Open" | "In Progress" | "Resolved" | "Closed";

// Campo do formulário de configuração, no formato JSON Schema que o backend gera
export interface ConnectorConfigField {
  title?: string;
  type?: string;
  format?: "password" | "email";
  placeholder?: string;
  anyOf?: { type?: string }[];
}

export interface ConnectorInfo {
  provider: string;
  label: string;
  supports_webhooks: boolean;
  config_schema: {
    properties: Record<string, ConnectorConfigField>;
    required?: string[];
  };
  default_mapping: {
    status_map: Record<string, CanonicalStatus>;
    default_status: CanonicalStatus;
    module_source: string;
    module_label_prefix: string;
    default_module: string;
    // Repetido: labels que marcam a repetição e tipos de link de duplicata
    recurring_labels: string[];
    duplicate_link_types: string[];
  };
  // Origens da parte do sistema que a ferramenta oferece; a primeira é o padrão
  module_sources: { value: string; label: string }[];
  // A ferramenta tem links entre tickets (Jira, Azure DevOps): a tela mostra os tipos de link
  supports_duplicate_links: boolean;
}

export interface ConnectorPreviewStatus {
  raw: string;
  mapped: CanonicalStatus | "Mixed";
  // "status": mapeado; "label": movido por label; "default": não mapeado
  mapped_by: "status" | "label" | "default";
  count: number;
}

export interface ConnectorPreview {
  provider: string;
  fetched: number;
  statuses: ConnectorPreviewStatus[];
  unmapped_statuses: string[];
  types: Record<string, number>;
  severities: Record<string, number>;
  found_in: Record<string, number>;
  modules: Record<string, number>;
  // Tickets sem parte do sistema na ferramenta: vão para o grupo padrão (default_module)
  without_module: number;
  default_module: string;
  // Tickets que o time já marcou como repetição, com a label ou com um link de duplicata
  with_recurring_label: number;
  with_duplicate_link: number;
  warnings: string[];
  statuses_available: CanonicalStatus[];
  sample: {
    external_key: string;
    title: string;
    raw_status: string | null;
    status: CanonicalStatus;
    severity: string;
    issue_type: string;
    found_in: string;
    module_name: string;
    source_url: string | null;
  }[];
}

export interface ConnectorSyncResult {
  provider: string;
  synced_total: number;
  created: number;
  updated: number;
  // Tickets com o histórico real de status; os outros têm as transições reconstruídas
  with_history: number;
}

// Override do time sobre o mapping padrão da ferramenta
export interface ConnectionMapping {
  status_map?: Record<string, CanonicalStatus>;
  // Parte do sistema: "epic", "labels" (com o prefixo abaixo) ou "field:<nome>"
  module_source?: string;
  module_label_prefix?: string;
  // Repetido: labels que marcam a repetição e tipos de link de duplicata
  recurring_labels?: string[];
  duplicate_link_types?: string[];
  [field: string]: unknown;
}

export interface SavedConnection {
  id: string;
  name: string;
  provider: string;
  provider_label: string;
  // Sem as credenciais: elas nunca voltam do servidor
  config: Record<string, string | null>;
  saved_secrets: string[];
  // false quando a chave de criptografia mudou e as credenciais precisam ser digitadas de novo
  credentials_ok: boolean;
  mapping: ConnectionMapping;
  created_at: string;
  updated_at: string;
  ticket_count: number;
  // Tickets apagados na ferramenta ou fora do filtro da conexão
  removed_count: number;
  last_sync: {
    at: string;
    status: "ok" | "error";
    message: string | null;
    total: number | null;
    created: number | null;
    updated: number | null;
    // Tickets que vieram com o histórico real de status
    with_history: number | null;
    // "full": tudo, com histórico e checagem de removidos; "incremental": só o que mudou
    kind: "full" | "incremental" | null;
    // Marcados como removidos neste sync; null quando a checagem não rodou
    removed: number | null;
  } | null;
  schedule: ConnectionSchedule;
  // O mapping ou o filtro mudou: o próximo sync é completo
  needs_full_sync: boolean;
  // Sync em segundo plano: a tela acompanha até virar false
  sync_running: boolean;
  sync_started_at: string | null;
  webhook: ConnectionWebhook;
}

export type LastSync = NonNullable<SavedConnection["last_sync"]>;

export interface ConnectionSchedule {
  // 0 = sync automático desligado para esta conexão
  interval_minutes: number;
  // false: SYNC_SCHEDULER=0 no servidor, só sync manual
  scheduler_enabled: boolean;
  next_run_at: string | null;
}

export interface ConnectionWebhook {
  supported: boolean;
  enabled: boolean;
  // Relativo à URL pública da API
  path: string;
  last_received_at: string | null;
  // Passo a passo para configurar na ferramenta
  setup: string;
}

export interface ConnectionSyncStart {
  // false: já havia um sync rodando para a conexão
  started: boolean;
  connection: SavedConnection;
}

// Novos e recorrentes no período (GET /api/metrics/recurrence)
export interface RecurrenceTotals {
  new: number;
  recurring: number;
  // Um ticket pode ser reaberto e repetido: os dois somados podem passar de recurring
  reopened: number;
  repeated: number;
  // Cópia de um bug que ainda estava aberto: nem novo nem recorrente
  duplicate_reports: number;
  // Abertos agora, qualquer que seja o período
  open: number;
}

export interface RecurrenceWeek {
  // Segunda-feira da semana (YYYY-MM-DD); a primeira e a última podem ter só parte dos dias
  start: string;
  new: number;
  recurring: number;
}

// Parte do sistema (epic, componente, área...) com novos ou recorrentes no período
export interface RecurrenceModule {
  id: string;
  name: string;
  url: string | null;
  // Time dono (nome da conexão): separa epics com o mesmo nome em times diferentes
  team: string;
  new: number;
  recurring: number;
  open: number;
}

export interface RecurrenceSummary {
  from: string;
  to: string;
  type: string;
  totals: RecurrenceTotals;
  weeks: RecurrenceWeek[];
  // As com mais problemas primeiro
  modules: RecurrenceModule[];
}

export type RecurrenceKind = "new" | "recurring" | "duplicate";

// Linha das listas de novos, recorrentes e duplicatas (GET /api/metrics/recurrence/tickets)
export interface RecurrenceTicket {
  id: string;
  key: string;
  title: string;
  url: string | null;
  kind: RecurrenceKind;
  // Por que é recorrente: reaberto, repetido ou os dois
  reasons: ("reopened" | "repeated")[];
  reopen_count: number;
  last_reopened_at: string | null;
  // Repetido: o problema anterior; duplicata: o bug ainda aberto que ela copia
  original: { key: string; url: string | null } | null;
  // Label que marcou a repetição
  label: string | null;
  status: CanonicalStatus;
  raw_status: string | null;
  severity: string;
  issue_type: string;
  created_at: string;
  module: { id: string; name: string; url: string | null } | null;
  // Nome da conexão; null na ingestão manual
  connection: string | null;
  provider: string;
}

export interface RecurrenceTicketPage {
  total: number;
  items: RecurrenceTicket[];
}
