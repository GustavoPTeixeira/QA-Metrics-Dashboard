import {
  BoardTicket,
  ConnectionMapping,
  ConnectionSyncStart,
  ConnectorInfo,
  ConnectorPreview,
  DashboardKPIsResponse,
  HeatmapResponse,
  QuarantineCandidate,
  RecurrenceKind,
  RecurrenceSummary,
  RecurrenceTicketPage,
  SavedConnection,
} from "@/types/api";

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export async function checkApiHealth(): Promise<boolean> {
  try {
    const res = await fetch(`${API_BASE_URL}/health`, {
      cache: "no-store",
    });
    return res.ok;
  } catch {
    return false;
  }
}

export async function fetchDashboardKPIs(
  windowDays: number = 60
): Promise<DashboardKPIsResponse> {
  const res = await fetch(
    `${API_BASE_URL}/api/metrics/kpis?window_days=${windowDays}`,
    { cache: "no-store" }
  );
  if (!res.ok) {
    throw new Error(`Failed to fetch KPIs: ${res.status}`);
  }
  return res.json();
}

export async function fetchDashboardHeatmap(
  windowDays: number = 60
): Promise<HeatmapResponse> {
  const res = await fetch(
    `${API_BASE_URL}/api/metrics/heatmap?window_days=${windowDays}`,
    { cache: "no-store" }
  );
  if (!res.ok) {
    throw new Error(`Failed to fetch Heatmap: ${res.status}`);
  }
  return res.json();
}

export async function fetchQuarantineCandidates(
  windowDays: number = 60
): Promise<QuarantineCandidate[]> {
  const res = await fetch(
    `${API_BASE_URL}/api/metrics/quarantine?window_days=${windowDays}`,
    { cache: "no-store" }
  );
  if (!res.ok) {
    throw new Error(`Failed to fetch Quarantine list: ${res.status}`);
  }
  return res.json();
}

export async function fetchBoardTickets(
  limit: number = 25
): Promise<BoardTicket[]> {
  const res = await fetch(
    `${API_BASE_URL}/api/metrics/issues?limit=${limit}`,
    { cache: "no-store" }
  );
  if (!res.ok) {
    throw new Error(`Failed to fetch board tickets: ${res.status}`);
  }
  return res.json();
}

// Filtros de novos e recorrentes: período em dias UTC, os dois incluídos
export interface RecurrenceQuery {
  from: string;
  to: string;
  // "Bug", "Story", "Task", "Other" ou "all"
  type: string;
  connectionId: string | null;
  moduleId: string | null;
}

// Texto da query: serve também de chave para saber se os filtros mudaram
export function recurrenceParams(query: RecurrenceQuery): string {
  const params = new URLSearchParams({ from: query.from, to: query.to, type: query.type });
  if (query.connectionId) params.append("connection_id", query.connectionId);
  if (query.moduleId) params.append("module_id", query.moduleId);
  return params.toString();
}

export async function fetchRecurrenceSummary(params: string): Promise<RecurrenceSummary> {
  const res = await fetch(`${API_BASE_URL}/api/metrics/recurrence?${params}`, {
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Failed to fetch new and recurring counts: ${res.status}`);
  }
  return res.json();
}

// Uma página de uma das listas (novos, recorrentes ou duplicatas), com os mesmos filtros
export async function fetchRecurrenceTickets(
  params: string,
  kind: RecurrenceKind,
  offset: number,
  limit: number
): Promise<RecurrenceTicketPage> {
  const page = new URLSearchParams({ kind, offset: String(offset), limit: String(limit) });
  const res = await fetch(`${API_BASE_URL}/api/metrics/recurrence/tickets?${params}&${page}`, {
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Failed to fetch the ticket list: ${res.status}`);
  }
  return res.json();
}

// Rotas protegidas passam pelo proxy do servidor (src/app/api/backend), que adiciona a chave
const PROTECTED_API = "/api/backend";

async function backendRequest<T>(path: string, init?: { method?: string; body?: unknown }): Promise<T> {
  const res = await fetch(`${PROTECTED_API}/${path}`, {
    method: init?.method ?? "GET",
    headers: init?.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
    cache: "no-store",
  });
  if (!res.ok) {
    const errData = await res.json().catch(() => ({}));
    throw new Error(describeError(errData.detail) || `Request failed with status ${res.status}`);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

// O backend devolve texto ou {config: [{field, message}]} para erros de formulário
function describeError(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && "config" in detail) {
    const errors = (detail as { config: { field: string; message: string }[] }).config;
    return errors.map((e) => `${e.field}: ${e.message}`).join("; ");
  }
  return null;
}

export function fetchConnectors(): Promise<ConnectorInfo[]> {
  return backendRequest<ConnectorInfo[]>("connectors");
}

export interface ConnectorRequest {
  config: Record<string, string | null>;
  mapping?: ConnectionMapping;
}

export function previewConnector(provider: string, body: ConnectorRequest) {
  return backendRequest<ConnectorPreview>(`connectors/${provider}/preview`, { method: "POST", body });
}

// ------------------------------------------------------------ conexões salvas

export function fetchConnections(): Promise<SavedConnection[]> {
  return backendRequest<SavedConnection[]>("connections");
}

export function createConnection(body: {
  name: string;
  provider: string;
  config: Record<string, string | null>;
  mapping?: ConnectionMapping;
  sync_interval_minutes?: number;
}) {
  return backendRequest<SavedConnection>("connections", { method: "POST", body });
}

// Credencial vazia mantém a salva
export function updateConnection(
  id: string,
  body: {
    name?: string;
    config?: Record<string, string | null>;
    mapping?: ConnectionMapping;
    sync_interval_minutes?: number;
  }
) {
  return backendRequest<SavedConnection>(`connections/${id}`, { method: "PATCH", body });
}

export function deleteConnection(id: string) {
  return backendRequest<void>(`connections/${id}`, { method: "DELETE" });
}

export function previewConnection(id: string, body: Partial<ConnectorRequest>) {
  return backendRequest<ConnectorPreview>(`connections/${id}/preview`, { method: "POST", body });
}

// Começa o sync em segundo plano; o resultado aparece em last_sync quando sync_running volta a false
// full: busca tudo de novo, com histórico e checagem de tickets removidos na ferramenta
export function syncConnection(id: string, full = false) {
  return backendRequest<ConnectionSyncStart>(`connections/${id}/sync`, { method: "POST", body: { full } });
}

// O segredo só vem nesta resposta
export function enableWebhook(id: string) {
  return backendRequest<{ secret: string; connection: SavedConnection }>(`connections/${id}/webhook`, {
    method: "POST",
    body: {},
  });
}

export function disableWebhook(id: string) {
  return backendRequest<SavedConnection>(`connections/${id}/webhook`, { method: "DELETE" });
}

// URL que a ferramenta chama: a API pública, não o proxy do dashboard
export function webhookUrl(path: string): string {
  return `${API_BASE_URL.replace(/\/+$/, "")}${path}`;
}
