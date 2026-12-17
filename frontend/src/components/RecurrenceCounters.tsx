"use client";

import { RecurrenceTotals } from "@/types/api";
import { SERIES } from "@/lib/series";

export type RecurrenceList = "new" | "recurring" | "duplicate";

interface RecurrenceCountersProps {
  totals: RecurrenceTotals | null;
  // Recarregando: os números anteriores ficam na tela, esmaecidos
  isLoading: boolean;
  // Abre a lista do contador; sem ela, os contadores são só informativos
  onSelect?: (list: RecurrenceList) => void;
}

interface Tile {
  title: string;
  value: number;
  caption: string;
  hint?: string;
  swatch?: string;
  list?: RecurrenceList;
}

function tilesFor(t: RecurrenceTotals): Tile[] {
  return [
    {
      title: "New",
      value: t.new,
      caption: "First seen in the period",
      swatch: SERIES.new.swatch,
      list: "new",
    },
    {
      title: "Recurring",
      value: t.recurring,
      caption: `${t.reopened} reopened · ${t.repeated} repeated`,
      hint: "Reopened after being resolved, or a repeat of an earlier problem. A ticket can be both.",
      swatch: SERIES.recurring.swatch,
      list: "recurring",
    },
    {
      title: "Open now",
      value: t.open,
      caption: "Whatever the period",
    },
    {
      title: "Duplicate reports",
      value: t.duplicate_reports,
      caption: "Same bug reported twice",
      hint: "Copies of a bug that was still open. They are neither new nor recurring.",
      list: "duplicate",
    },
  ];
}

const TILE = "rounded-xl bg-slate-900/90 border border-slate-800 p-5 shadow-sm text-left";

export function RecurrenceCounters({ totals, isLoading, onSelect }: RecurrenceCountersProps) {
  if (!totals) {
    if (!isLoading) return null;
    return (
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 animate-pulse" aria-hidden="true">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="h-32 rounded-xl bg-slate-900 border border-slate-800" />
        ))}
      </div>
    );
  }

  return (
    <div
      aria-busy={isLoading}
      className={`grid grid-cols-2 lg:grid-cols-4 gap-4 transition-opacity ${isLoading ? "opacity-60" : ""}`}
    >
      {tilesFor(totals).map((tile) => {
        const content = (
          <>
            <span className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
              {tile.swatch && <span aria-hidden="true" className={`w-2.5 h-2.5 rounded-sm ${tile.swatch}`} />}
              {tile.title}
            </span>
            <span className="block mt-3 text-3xl font-bold tracking-tight text-white">
              {tile.value.toLocaleString("en-US")}
            </span>
            <span className="block mt-2 text-xs text-slate-400">{tile.caption}</span>
          </>
        );
        const { list } = tile;
        return list && onSelect ? (
          <button
            key={tile.title}
            type="button"
            title={tile.hint}
            onClick={() => onSelect(list)}
            className={`${TILE} transition-colors hover:border-indigo-500/50 focus:outline-none focus-visible:border-indigo-500`}
          >
            {content}
          </button>
        ) : (
          <div key={tile.title} title={tile.hint} className={TILE}>
            {content}
          </div>
        );
      })}
    </div>
  );
}
