"use client";

import { useState } from "react";
import { RecurrenceWeek } from "@/types/api";
import { DateRange, addDays, daysInRange, formatDay } from "@/lib/period";
import { SERIES } from "@/lib/series";
import { SeriesLegend } from "./SeriesLegend";

interface WeeklyTrendProps {
  weeks: RecurrenceWeek[];
  // Período dos dados: a primeira e a última semana só contam os dias dentro dele
  range: DateRange;
}

interface WeekBar extends RecurrenceWeek {
  // Primeiro dia da semana dentro do período
  first: string;
  label: string;
  // Dias da semana dentro do período (1 a 7)
  days: number;
  total: number;
}

// Mais semanas que isso: só alguns rótulos no eixo, para não se sobreporem
const MAX_LABELS = 8;

// "Dec 1–6", "Nov 30 – Dec 6" ou "Dec 14"
function weekLabel(first: string, last: string): string {
  if (first === last) return formatDay(first);
  if (first.slice(0, 7) === last.slice(0, 7)) return `${formatDay(first)}–${Number(last.slice(8))}`;
  return `${formatDay(first)} – ${formatDay(last)}`;
}

function toBars(weeks: RecurrenceWeek[], range: DateRange): WeekBar[] {
  return weeks.map((week) => {
    const first = week.start < range.from ? range.from : week.start;
    const sunday = addDays(week.start, 6);
    const last = sunday > range.to ? range.to : sunday;
    return {
      ...week,
      first,
      label: weekLabel(first, last),
      days: daysInRange({ from: first, to: last }),
      total: week.new + week.recurring,
    };
  });
}

// Topo do eixo: um número redondo logo acima do maior total
function axisMax(value: number): number {
  const power = 10 ** Math.floor(Math.log10(Math.max(value, 1)));
  const step = [1, 2, 4, 5, 6, 8, 10].find((s) => s * power >= value) ?? 10;
  return step * power;
}

function partialText(bar: WeekBar): string {
  return bar.days < 7 ? ` (partial week, ${bar.days} of 7 days)` : "";
}

export function WeeklyTrend({ weeks, range }: WeeklyTrendProps) {
  const [showTable, setShowTable] = useState(false);
  const bars = toBars(weeks, range);
  const max = axisMax(Math.max(0, ...bars.map((b) => b.total)));
  const ticks = max % 2 === 0 ? [0, max / 2, max] : [0, max];
  const labelEvery = Math.ceil(bars.length / MAX_LABELS);
  const empty = bars.every((b) => b.total === 0);

  return (
    <div className="rounded-xl bg-slate-900/90 border border-slate-800 p-6 shadow-sm space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-white">New and recurring per week</h2>
          <p className="text-xs text-slate-400">Monday to Sunday, UTC</p>
        </div>
        {!empty && (
          <button
            type="button"
            aria-pressed={showTable}
            onClick={() => setShowTable(!showTable)}
            className="px-2.5 py-1 rounded-lg text-xs font-medium border border-slate-700 bg-slate-800 text-slate-200 hover:bg-slate-700 transition-colors"
          >
            {showTable ? "Show chart" : "Show table"}
          </button>
        )}
      </div>

      {empty ? (
        <p className="py-12 text-center text-sm text-slate-400">No new or recurring tickets in this period.</p>
      ) : showTable ? (
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-slate-800 text-[11px] uppercase text-slate-400">
              <th className="py-2 pr-3 text-left font-semibold">Week</th>
              <th className="py-2 px-3 text-right font-semibold">New</th>
              <th className="py-2 pl-3 text-right font-semibold">Recurring</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60 tabular-nums">
            {bars.map((bar) => (
              <tr key={bar.start}>
                <td className="py-1.5 pr-3 text-slate-300">
                  {bar.label}
                  {bar.days < 7 && <span className="text-slate-500"> · partial</span>}
                </td>
                <td className="py-1.5 px-3 text-right text-slate-200">{bar.new}</td>
                <td className="py-1.5 pl-3 text-right text-slate-200">{bar.recurring}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <>
          <SeriesLegend />
          <div className="flex gap-2">
            <div aria-hidden="true" className="relative w-8 h-40 text-[10px] text-slate-500 tabular-nums">
              {ticks.map((tick) => (
                <span
                  key={tick}
                  className="absolute right-0 translate-y-1/2"
                  style={{ bottom: `${(tick / max) * 100}%` }}
                >
                  {tick}
                </span>
              ))}
            </div>
            <div className="flex-1 min-w-0">
              <div className="relative h-40">
                {ticks.map((tick) => (
                  <div
                    key={tick}
                    aria-hidden="true"
                    className={`absolute inset-x-0 border-t ${tick === 0 ? "border-slate-600" : "border-slate-800"}`}
                    style={{ bottom: `${(tick / max) * 100}%` }}
                  />
                ))}
                <div className="absolute inset-0 flex items-end gap-1">
                  {bars.map((bar, i) => (
                    // A coluna inteira é a área do mouse e do teclado, maior que a barra
                    <div
                      key={bar.start}
                      tabIndex={0}
                      aria-label={`${bar.label}${partialText(bar)}: ${bar.new} new, ${bar.recurring} recurring`}
                      className="group relative flex-1 h-full flex flex-col justify-end items-center rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
                    >
                      <div
                        className="w-full max-w-12 flex flex-col gap-0.5 transition group-hover:brightness-125"
                        style={{ height: `${(bar.total / max) * 100}%` }}
                      >
                        {bar.new > 0 && (
                          <div className={`${SERIES.new.swatch} rounded-t`} style={{ flex: `${bar.new} 1 0` }} />
                        )}
                        {bar.recurring > 0 && (
                          <div
                            className={`${SERIES.recurring.swatch} ${bar.new > 0 ? "" : "rounded-t"}`}
                            style={{ flex: `${bar.recurring} 1 0` }}
                          />
                        )}
                      </div>
                      <div
                        aria-hidden="true"
                        className={`pointer-events-none absolute bottom-full mb-2 z-10 hidden group-hover:block group-focus-visible:block w-max rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs shadow-lg ${
                          i === 0 ? "left-0" : i === bars.length - 1 ? "right-0" : "left-1/2 -translate-x-1/2"
                        }`}
                      >
                        <p className="text-slate-400">
                          {bar.label}
                          {partialText(bar)}
                        </p>
                        <p className="mt-1 flex items-center gap-2">
                          <span className={`w-3 h-0.5 ${SERIES.new.swatch}`} />
                          <span className="font-semibold text-white tabular-nums">{bar.new}</span>
                          <span className="text-slate-400">New</span>
                        </p>
                        <p className="flex items-center gap-2">
                          <span className={`w-3 h-0.5 ${SERIES.recurring.swatch}`} />
                          <span className="font-semibold text-white tabular-nums">{bar.recurring}</span>
                          <span className="text-slate-400">Recurring</span>
                        </p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
              <div aria-hidden="true" className="mt-2 flex gap-1 text-[10px] text-slate-500">
                {bars.map((bar, i) => (
                  <div key={bar.start} className="flex-1 min-w-0 text-center leading-tight">
                    {labelEvery === 1 ? (
                      <>
                        <span className="block truncate">{bar.label}</span>
                        {bar.days < 7 && <span className="block">partial</span>}
                      </>
                    ) : (
                      i % labelEvery === 0 && <span className="block truncate">{formatDay(bar.first)}</span>
                    )}
                  </div>
                ))}
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
