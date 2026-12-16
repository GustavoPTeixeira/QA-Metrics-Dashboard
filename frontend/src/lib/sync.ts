import { LastSync } from "@/types/api";

export interface Notice {
  message: string;
  tone: "ok" | "error";
}

export const REMOVED_AT_SOURCE_HINT =
  "Deleted in the tool or no longer matches this connection's filter. It stays on the board and is left out of the metrics.";

// Resumo do último sync para o QA; avisa quando parte do histórico não pôde ser importada
export function describeSync(name: string, last: LastSync): Notice {
  if (last.status === "error") {
    return { tone: "error", message: `"${name}" sync failed: ${last.message ?? "unknown error"}` };
  }
  // O servidor descreve o que aconteceu (completo ou incremental, limite, removidos)
  let message = `"${name}" synced. ${last.message ?? `${last.total} tickets`}.`;
  const partialHistory =
    last.kind !== "incremental" && last.with_history !== null && last.total !== null && last.with_history < last.total;
  if (partialHistory) {
    message += " Tickets without imported history may have less precise MTTR and reopens.";
  }
  if (last.removed) {
    message += ` ${last.removed === 1 ? "It's" : "They're"} marked "Removed at source": still on the board, left out of the metrics.`;
  }
  return { tone: "ok", message };
}

// Resumo curto para a linha da conexão
export function syncSummary(last: LastSync): string {
  if (last.kind === "incremental") {
    if (!last.total) return "no changes";
    return `${last.total} changed ticket${last.total === 1 ? "" : "s"}`;
  }
  const counts = `${last.total} tickets (${last.created} new, ${last.updated} updated)`;
  return last.kind === "full" ? `full, ${counts}` : counts;
}

export const SYNC_INTERVALS: { minutes: number; label: string }[] = [
  { minutes: 0, label: "Off" },
  { minutes: 15, label: "Every 15 min" },
  { minutes: 30, label: "Every 30 min" },
  { minutes: 60, label: "Every hour" },
  { minutes: 360, label: "Every 6 hours" },
  { minutes: 1440, label: "Once a day" },
];

export function intervalLabel(minutes: number): string {
  const known = SYNC_INTERVALS.find((i) => i.minutes === minutes);
  if (known) return known.label;
  return minutes % 60 === 0 ? `Every ${minutes / 60} hours` : `Every ${minutes} min`;
}

export function timeUntil(iso: string): string {
  const minutes = Math.round((new Date(iso).getTime() - Date.now()) / 60000);
  if (minutes < 1) return "any moment now";
  if (minutes < 60) return `in ${minutes} min`;
  const hours = Math.round(minutes / 60);
  return `in ${hours} h`;
}

export function timeAgo(iso: string): string {
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days} day${days > 1 ? "s" : ""} ago`;
  return new Date(iso).toLocaleDateString();
}
