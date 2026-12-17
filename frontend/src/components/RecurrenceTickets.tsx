"use client";

import { ReactNode } from "react";
import { RecurrenceKind, RecurrenceTicket, RecurrenceTotals } from "@/types/api";
import { formatDay } from "@/lib/period";
import { useRecurrenceTickets } from "@/lib/useRecurrenceTickets";
import { SEVERITY_BADGE, STATUS_BADGE } from "./BoardExplorer";

interface RecurrenceTicketsProps {
  // Filtros da tela (de recurrenceParams); null enquanto o período não vale
  params: string | null;
  reloadCount: number;
  tab: RecurrenceKind;
  onTabChange: (tab: RecurrenceKind) => void;
  // Os números das abas: os mesmos dos contadores
  totals: RecurrenceTotals;
}

const TABS: { kind: RecurrenceKind; label: string; count: (t: RecurrenceTotals) => number; empty: string }[] = [
  {
    kind: "recurring",
    label: "Recurring",
    count: (t) => t.recurring,
    empty: "No recurring tickets in this period.",
  },
  { kind: "new", label: "New", count: (t) => t.new, empty: "No new tickets in this period." },
  {
    kind: "duplicate",
    label: "Duplicate reports",
    count: (t) => t.duplicate_reports,
    empty: "No duplicate reports in this period.",
  },
];

const LINK =
  "font-mono underline decoration-slate-600 underline-offset-2 hover:text-indigo-300 hover:decoration-indigo-400";

function TicketKey({ ticketKey, url }: { ticketKey: string; url: string | null }) {
  if (!url) return <span className="font-mono">{ticketKey}</span>;
  return (
    <a href={url} target="_blank" rel="noopener noreferrer" className={LINK}>
      {ticketKey}
    </a>
  );
}

// Por que o ticket está na lista: reaberto, repetido (de qual ticket ou por qual label) ou duplicata
function reasonsOf(t: RecurrenceTicket): ReactNode[] {
  if (t.kind === "duplicate") {
    if (!t.original) return ["Copy of a bug that was still open"];
    return [
      <>
        Copy of <TicketKey ticketKey={t.original.key} url={t.original.url} /> while it was open
      </>,
    ];
  }
  const parts: ReactNode[] = [];
  if (t.reasons.includes("reopened")) {
    parts.push(t.reopen_count === 1 ? "Reopened once" : `Reopened ${t.reopen_count}×`);
  }
  if (t.reasons.includes("repeated")) {
    if (t.original) {
      parts.push(
        <>
          Repeat of <TicketKey ticketKey={t.original.key} url={t.original.url} />
        </>
      );
    }
    if (t.label) parts.push(`Label "${t.label}"`);
    if (!t.original && !t.label) parts.push("Repeat of an earlier problem");
  }
  return parts;
}

// Quando apareceu no período: a última reabertura ou a criação
function whenOf(t: RecurrenceTicket): string {
  return formatDay((t.last_reopened_at ?? t.created_at).slice(0, 10));
}

export function RecurrenceTickets({ params, reloadCount, tab, onTabChange, totals }: RecurrenceTicketsProps) {
  const list = useRecurrenceTickets(params, tab, reloadCount);
  const current = TABS.find((t) => t.kind === tab) ?? TABS[0];
  const isNew = tab === "new";

  return (
    <div className="rounded-xl bg-slate-900/90 border border-slate-800 p-6 shadow-sm space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-white">Tickets in the period</h2>
          <p className="text-xs text-slate-400">Most recent first</p>
        </div>
        <div
          role="group"
          aria-label="Ticket list"
          className="flex items-center self-start bg-slate-950 p-1 rounded-lg border border-slate-800"
        >
          {TABS.map((t) => {
            const active = t.kind === tab;
            return (
              <button
                key={t.kind}
                type="button"
                aria-pressed={active}
                onClick={() => onTabChange(t.kind)}
                className={`px-2.5 py-1 text-xs font-medium rounded-md transition-colors ${
                  active ? "bg-indigo-600 text-white shadow-sm" : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {t.label} <span className="tabular-nums opacity-80">{t.count(totals).toLocaleString("en-US")}</span>
              </button>
            );
          })}
        </div>
      </div>

      {list.error && <p className="text-xs text-rose-300">{list.error}</p>}

      {list.items.length === 0 ? (
        <p className="py-10 text-center text-sm text-slate-400">{list.isLoading ? "Loading…" : current.empty}</p>
      ) : (
        <div
          aria-busy={list.isLoading}
          className={`overflow-x-auto transition-opacity ${list.isLoading ? "opacity-60" : ""}`}
        >
          <table className="w-full min-w-[48rem] text-sm text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-800 text-xs uppercase text-slate-400">
                <th className="py-3 pr-3 font-semibold">Key</th>
                <th className="py-3 px-3 font-semibold">Title</th>
                <th className="py-3 px-3 font-semibold">{isNew ? "Severity" : "Why"}</th>
                <th className="py-3 px-3 font-semibold">Epic / area</th>
                <th className="py-3 px-3 text-center font-semibold">Status</th>
                <th className="py-3 pl-3 text-right font-semibold" title="Last reopened or created">
                  When
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {list.items.map((t) => (
                <tr key={t.id} className="hover:bg-slate-800/30 transition-colors">
                  <td className="py-3 pr-3 text-xs font-semibold text-white whitespace-nowrap">
                    <TicketKey ticketKey={t.key} url={t.url} />
                  </td>
                  <td className="py-3 px-3 max-w-xs">
                    <div className="truncate text-xs text-slate-200" title={t.title}>
                      {t.title}
                    </div>
                    <div className="mt-0.5 truncate text-[11px] text-slate-500">
                      {t.issue_type} · {t.connection ?? t.provider}
                    </div>
                  </td>
                  <td className="py-3 px-3 text-xs text-slate-300">
                    {isNew ? (
                      <span
                        className={`inline-block text-[11px] font-medium px-2 py-0.5 rounded border ${
                          SEVERITY_BADGE[t.severity] || SEVERITY_BADGE.Medium
                        }`}
                      >
                        {t.severity}
                      </span>
                    ) : (
                      reasonsOf(t).map((part, i) => (
                        <span key={i}>
                          {i > 0 && " · "}
                          {part}
                        </span>
                      ))
                    )}
                  </td>
                  <td className="py-3 px-3 text-xs text-slate-300">{t.module?.name ?? "—"}</td>
                  <td className="py-3 px-3 text-center">
                    <span
                      className={`inline-block text-[11px] font-medium px-2 py-0.5 rounded-full border whitespace-nowrap ${
                        STATUS_BADGE[t.status] || STATUS_BADGE.Open
                      }`}
                    >
                      {t.status}
                    </span>
                  </td>
                  <td className="py-3 pl-3 text-right text-xs text-slate-400 whitespace-nowrap tabular-nums">
                    {whenOf(t)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {list.items.length > 0 && (
        <div className="flex items-center justify-between gap-3 text-xs text-slate-400">
          <span>
            Showing {list.items.length.toLocaleString("en-US")} of {list.total.toLocaleString("en-US")}
          </span>
          {list.items.length < list.total && (
            <button
              type="button"
              onClick={list.loadMore}
              disabled={list.loadingMore || list.isLoading}
              className="px-3 py-1.5 rounded-lg text-xs font-medium border border-slate-700 bg-slate-800 text-slate-200 hover:bg-slate-700 transition-colors disabled:opacity-50"
            >
              {list.loadingMore ? "Loading…" : "Show more"}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
