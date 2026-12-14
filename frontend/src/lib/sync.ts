import { LastSync } from "@/types/api";

export interface Notice {
  message: string;
  tone: "ok" | "error";
}

// Resumo do último sync para o QA; avisa quando parte do histórico não pôde ser importada
export function describeSync(name: string, last: LastSync): Notice {
  if (last.status === "error") {
    return { tone: "error", message: `"${name}" sync failed: ${last.message ?? "unknown error"}` };
  }
  let message = `Synced ${last.total} tickets from "${name}" (${last.created} new, ${last.updated} updated).`;
  if (last.with_history !== null && last.total !== null && last.with_history < last.total) {
    message += ` Status history imported for ${last.with_history}; the others have their transitions rebuilt from their current status, so their MTTR and reopens may be less precise.`;
  }
  return { tone: "ok", message };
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
