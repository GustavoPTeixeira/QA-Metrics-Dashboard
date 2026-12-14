import {
  BoardTicket,
  CanonicalStatus,
  ConnectorInfo,
  ConnectorPreview,
  ConnectorSyncResult,
  DashboardKPIsResponse,
  HeatmapResponse,
  QuarantineCandidate,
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

// TODO(M2): a chave de ingestão sai do bundle quando o sync passar por uma rota do servidor
const INGEST_API_KEY = "qa-secret-token";

export async function fetchConnectors(): Promise<ConnectorInfo[]> {
  const res = await fetch(`${API_BASE_URL}/api/connectors`, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`Failed to load connectors: ${res.status}`);
  }
  return res.json();
}

interface ConnectorRequest {
  config: Record<string, string | null>;
  mapping?: { status_map: Record<string, CanonicalStatus> };
}

async function postConnector<T>(
  provider: string,
  action: "preview" | "sync",
  body: ConnectorRequest
): Promise<T> {
  const res = await fetch(`${API_BASE_URL}/api/connectors/${provider}/${action}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-API-Key": INGEST_API_KEY },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const errData = await res.json().catch(() => ({}));
    throw new Error(describeError(errData.detail) || `Request failed with status ${res.status}`);
  }
  return res.json();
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

export function previewConnector(provider: string, body: ConnectorRequest) {
  return postConnector<ConnectorPreview>(provider, "preview", body);
}

export function syncConnector(provider: string, body: ConnectorRequest) {
  return postConnector<ConnectorSyncResult>(provider, "sync", body);
}
