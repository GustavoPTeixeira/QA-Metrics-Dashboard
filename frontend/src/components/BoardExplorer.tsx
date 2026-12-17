"use client";

import { Cable, Kanban } from "lucide-react";
import { BoardTicket } from "@/types/api";
import { REMOVED_AT_SOURCE_HINT } from "@/lib/sync";
import { ConnectionsPanel } from "./ConnectionsPanel";

interface BoardExplorerProps {
  tickets: BoardTicket[];
  onSyncComplete: () => void;
  // Muda quando um sync agendado ou webhook trouxe dados novos
  sourceChanges: number;
  // Painel de conexões aberto; a tela vazia da página também abre
  connectionsOpen: boolean;
  onConnectionsOpenChange: (open: boolean) => void;
}

const PROVIDER_BADGE: Record<string, string> = {
  Jira: "bg-blue-500/15 text-blue-300 border-blue-500/30",
  GitHub: "bg-slate-700/60 text-slate-200 border-slate-600",
  "Azure DevOps": "bg-sky-500/15 text-sky-300 border-sky-500/30",
  Trello: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
  Manual: "bg-slate-800 text-slate-300 border-slate-700",
};

export const SEVERITY_BADGE: Record<string, string> = {
  Critical: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  High: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  Medium: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
  Low: "bg-slate-800 text-slate-300 border-slate-700",
};

export const STATUS_BADGE: Record<string, string> = {
  Open: "bg-rose-500/10 text-rose-400 border-rose-500/20",
  "In Progress": "bg-amber-500/10 text-amber-400 border-amber-500/20",
  Resolved: "bg-emerald-500/10 text-emerald-400 border-emerald-500/20",
  Closed: "bg-slate-800 text-slate-400 border-slate-700",
};

export function BoardExplorer({
  tickets,
  onSyncComplete,
  sourceChanges,
  connectionsOpen,
  onConnectionsOpenChange,
}: BoardExplorerProps) {
  return (
    <div className="rounded-xl bg-slate-900/90 border border-slate-800 p-6 shadow-sm space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div className="flex items-center gap-2.5">
          <div className="p-2 rounded-lg bg-indigo-500/10 text-indigo-400">
            <Kanban className="w-4 h-4" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-white">
              Live Defect Board &amp; External Integrations
            </h2>
            <p className="text-xs text-slate-400">
              Tickets from Jira, GitHub, Azure DevOps and Trello in one place
            </p>
          </div>
        </div>

        <button
          onClick={() => onConnectionsOpenChange(!connectionsOpen)}
          aria-expanded={connectionsOpen}
          className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-xs font-medium bg-indigo-600 hover:bg-indigo-500 text-white transition-colors self-start sm:self-auto"
        >
          <Cable className="w-4 h-4" />
          {connectionsOpen ? "Hide connections" : "Connections"}
        </button>
      </div>

      {connectionsOpen && (
        <ConnectionsPanel onSyncComplete={onSyncComplete} sourceChanges={sourceChanges} />
      )}

      {/* Sem tickets, o aviso no topo da página já explica e abre as conexões */}
      {tickets.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-800 text-xs uppercase text-slate-400">
                <th className="py-3 pr-4 font-semibold">Source</th>
                <th className="py-3 px-3 font-semibold">Key</th>
                <th className="py-3 px-3 font-semibold">Title</th>
                <th className="py-3 px-3 font-semibold">Epic / area</th>
                <th className="py-3 px-3 text-center font-semibold">Severity</th>
                <th className="py-3 px-3 text-center font-semibold">Status</th>
                <th className="py-3 pl-4 text-right font-semibold">Environment</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {tickets.map((t) => (
                <tr
                  key={t.id}
                  className={`hover:bg-slate-800/30 transition-colors ${t.removed_at_source ? "opacity-60" : ""}`}
                >
                  <td className="py-3 pr-4">
                    <span
                      className={`inline-block text-[11px] font-medium px-2 py-0.5 rounded border ${
                        PROVIDER_BADGE[t.provider] || PROVIDER_BADGE.Manual
                      }`}
                    >
                      {t.provider}
                    </span>
                    {t.project && (
                      <div className="text-[11px] text-slate-500 mt-1 max-w-[10rem] truncate">
                        {t.project}
                      </div>
                    )}
                  </td>
                  <td className="py-3 px-3 font-mono text-xs font-semibold text-white">
                    {t.source_url ? (
                      <a
                        href={t.source_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="underline decoration-slate-600 underline-offset-2 hover:text-indigo-300 hover:decoration-indigo-400"
                        title={`Open ${t.external_key} in ${t.provider}`}
                      >
                        {t.external_key}
                      </a>
                    ) : (
                      t.external_key
                    )}
                  </td>
                  <td className="py-3 px-3 text-xs text-slate-200 max-w-md">
                    <div className="truncate">{t.title}</div>
                    <div className="text-[11px] text-slate-500 mt-0.5">
                      {t.issue_type}
                      {t.assignee ? ` · ${t.assignee}` : " · Unassigned"}
                      {t.removed_at_source && (
                        <span
                          title={REMOVED_AT_SOURCE_HINT}
                          className="ml-2 inline-block px-1.5 py-px rounded border border-amber-500/30 bg-amber-500/10 text-amber-300"
                        >
                          Removed at source
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="py-3 px-3 text-xs text-slate-300">
                    {t.module_url ? (
                      <a
                        href={t.module_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="underline decoration-slate-600 underline-offset-2 hover:text-indigo-300 hover:decoration-indigo-400"
                        title={`Open ${t.module_name} in ${t.provider}`}
                      >
                        {t.module_name}
                      </a>
                    ) : (
                      t.module_name
                    )}
                  </td>
                  <td className="py-3 px-3 text-center">
                    <span
                      className={`inline-block text-[11px] font-medium px-2 py-0.5 rounded border ${
                        SEVERITY_BADGE[t.severity] || SEVERITY_BADGE.Medium
                      }`}
                    >
                      {t.severity}
                    </span>
                  </td>
                  <td className="py-3 px-3 text-center">
                    <span
                      className={`inline-block text-[11px] font-medium px-2 py-0.5 rounded-full border ${
                        STATUS_BADGE[t.status] || STATUS_BADGE.Open
                      }`}
                    >
                      {t.status}
                    </span>
                  </td>
                  <td className="py-3 pl-4 text-right font-mono text-xs text-slate-400">
                    {t.found_in}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
