"use client";

import { useId } from "react";
import { X } from "lucide-react";
import { DateRange, PERIOD_PRESETS, PeriodChoice, formatRange } from "@/lib/period";

// Filtros da tela inicial: valem para os contadores, o gráfico, as epics e as listas
export interface HomeFilters {
  period: PeriodChoice;
  // null: todos os times
  connectionId: string | null;
  // "Bug", "Story", "Task", "Other" ou "all"
  issueType: string;
  // Escolhida com um clique na lista de epics; null: todas
  module: { id: string; name: string } | null;
}

export const DEFAULT_FILTERS: HomeFilters = {
  period: { kind: "preset", days: 30 },
  connectionId: null,
  issueType: "Bug",
  module: null,
};

const TYPE_OPTIONS = [
  { value: "Bug", label: "Bugs" },
  { value: "Story", label: "Stories" },
  { value: "Task", label: "Tasks" },
  { value: "Other", label: "Other types" },
  { value: "all", label: "All types" },
];

interface FilterBarProps {
  filters: HomeFilters;
  onChange: (filters: HomeFilters) => void;
  // Período em datas; null enquanto o dia de hoje não é conhecido
  range: DateRange | null;
  rangeError: string | null;
  today: string | null;
  // Times que dá para escolher; vazio esconde o filtro
  connections: { id: string; name: string }[];
}

const SEGMENT = "px-2.5 py-1 text-xs font-medium rounded-md transition-colors disabled:opacity-50";
const SEGMENT_ON = "bg-indigo-600 text-white shadow-sm";
const SEGMENT_OFF = "text-slate-400 hover:text-slate-200";
const FIELD =
  "bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-indigo-500";

export function FilterBar({ filters, onChange, range, rangeError, today, connections }: FilterBarProps) {
  const fromId = useId();
  const toId = useId();
  const { period, module } = filters;
  const custom = period.kind === "custom" ? period : null;

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-3">
        <div
          role="group"
          aria-label="Period"
          className="flex items-center bg-slate-950 p-1 rounded-lg border border-slate-800"
        >
          {PERIOD_PRESETS.map((days) => {
            const active = period.kind === "preset" && period.days === days;
            return (
              <button
                key={days}
                type="button"
                aria-pressed={active}
                onClick={() => onChange({ ...filters, period: { kind: "preset", days } })}
                className={`${SEGMENT} ${active ? SEGMENT_ON : SEGMENT_OFF}`}
              >
                {days} days
              </button>
            );
          })}
          <button
            type="button"
            aria-pressed={custom !== null}
            disabled={!range}
            // Começa com o período que está na tela
            onClick={() => {
              if (!custom && range) onChange({ ...filters, period: { kind: "custom", ...range } });
            }}
            className={`${SEGMENT} ${custom ? SEGMENT_ON : SEGMENT_OFF}`}
          >
            Custom
          </button>
        </div>

        {custom && (
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <label htmlFor={fromId} className="sr-only">
              Start date
            </label>
            <input
              id={fromId}
              type="date"
              value={custom.from}
              max={today ?? undefined}
              onChange={(e) => onChange({ ...filters, period: { ...custom, from: e.target.value } })}
              className={`${FIELD} [color-scheme:dark]`}
            />
            <span aria-hidden="true">to</span>
            <label htmlFor={toId} className="sr-only">
              End date
            </label>
            <input
              id={toId}
              type="date"
              value={custom.to}
              max={today ?? undefined}
              onChange={(e) => onChange({ ...filters, period: { ...custom, to: e.target.value } })}
              className={`${FIELD} [color-scheme:dark]`}
            />
          </div>
        )}

        {connections.length > 0 && (
          <select
            aria-label="Team"
            value={filters.connectionId ?? ""}
            // A epic escolhida é de um time: trocar o time limpa a epic
            onChange={(e) => onChange({ ...filters, connectionId: e.target.value || null, module: null })}
            className={FIELD}
          >
            <option value="">All teams</option>
            {connections.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        )}

        <select
          aria-label="Ticket type"
          value={filters.issueType}
          onChange={(e) => onChange({ ...filters, issueType: e.target.value })}
          className={FIELD}
        >
          {TYPE_OPTIONS.map((t) => (
            <option key={t.value} value={t.value}>
              {t.label}
            </option>
          ))}
        </select>

        {module && (
          <span className="inline-flex items-center gap-1.5 pl-2.5 pr-1 py-1 rounded-lg text-xs border border-indigo-500/30 bg-indigo-500/10 text-indigo-200">
            Epic: {module.name}
            <button
              type="button"
              aria-label={`Show every epic, not only ${module.name}`}
              onClick={() => onChange({ ...filters, module: null })}
              className="p-0.5 rounded hover:bg-indigo-500/20"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </span>
        )}
      </div>

      <p aria-live="polite" className={`text-xs ${rangeError ? "text-rose-300" : "text-slate-500"}`}>
        {rangeError ?? (range ? `${formatRange(range)} · UTC` : "\u00a0")}
      </p>
    </div>
  );
}
