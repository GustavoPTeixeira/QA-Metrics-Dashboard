import { ConnectorSyncResult } from "@/types/api";

// Resumo do sync para o QA; avisa quando parte do histórico não pôde ser importada
export function describeSync(name: string, result: ConnectorSyncResult): string {
  let text = `Synced ${result.synced_total} tickets from "${name}" (${result.created} new, ${result.updated} updated).`;
  if (result.with_history < result.synced_total) {
    text += ` Status history imported for ${result.with_history}; the others have their transitions rebuilt from their current status, so their MTTR and reopens may be less precise.`;
  }
  return text;
}
