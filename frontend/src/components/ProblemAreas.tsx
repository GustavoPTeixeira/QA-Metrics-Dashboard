"use client";

import { useState } from "react";
import { ExternalLink } from "lucide-react";
import { RecurrenceModule } from "@/types/api";
import { SERIES } from "@/lib/series";
import { SeriesLegend } from "./SeriesLegend";

interface ProblemAreasProps {
  // Já na ordem da API: as com mais problemas primeiro
  modules: RecurrenceModule[];
  // Epic escolhida no filtro; clicar nela de novo tira o filtro
  selectedId: string | null;
  onSelect: (module: { id: string; name: string } | null) => void;
}

// Quantas aparecem antes do "Show all"
const VISIBLE = 8;

export function ProblemAreas({ modules, selectedId, onSelect }: ProblemAreasProps) {
  const [showAll, setShowAll] = useState(false);
  const shown = showAll ? modules : modules.slice(0, VISIBLE);
  // Todas as barras na mesma escala
  const max = Math.max(1, ...modules.map((m) => m.new + m.recurring));
  // Epics de times diferentes com o mesmo nome: o time aparece ao lado
  const nameCount = new Map<string, number>();
  for (const m of modules) nameCount.set(m.name, (nameCount.get(m.name) ?? 0) + 1);

  return (
    <div className="rounded-xl bg-slate-900/90 border border-slate-800 p-6 shadow-sm space-y-4">
      <div>
        <h2 className="text-base font-semibold text-white">Where problems concentrate</h2>
        <p className="text-xs text-slate-400">Epic or area, most new and recurring first</p>
      </div>

      {modules.length === 0 ? (
        <p className="py-12 text-center text-sm text-slate-400">No new or recurring tickets in this period.</p>
      ) : (
        <>
          <SeriesLegend />
          {/* Em tela estreita a tabela rola para o lado, sem apertar os títulos */}
          <div className="overflow-x-auto">
            <table className="w-full min-w-[32rem] table-fixed text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[11px] uppercase text-slate-400">
                  <th className="w-[34%] py-2 pr-3 text-left font-semibold">Epic or area</th>
                  <th className="w-[24%] py-2 px-2 font-semibold">
                    <span className="sr-only">New and recurring</span>
                  </th>
                  <th className="w-[16%] py-2 pl-2 text-right font-semibold">Recurring</th>
                  <th className="w-[10%] py-2 pl-2 text-right font-semibold">New</th>
                  <th className="w-[16%] py-2 pl-2 text-right font-semibold">Open now</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {shown.map((m) => {
                  const selected = m.id === selectedId;
                  const total = m.new + m.recurring;
                  return (
                    <tr key={m.id} className={selected ? "bg-indigo-500/10" : "hover:bg-slate-800/30"}>
                      <td className="py-2 pr-3">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <button
                            type="button"
                            aria-pressed={selected}
                            title={selected ? "Show every epic" : `Show only ${m.name}`}
                            onClick={() => onSelect(selected ? null : { id: m.id, name: m.name })}
                            className="min-w-0 truncate text-left text-slate-200 hover:text-indigo-300 focus:outline-none focus-visible:underline"
                          >
                            {m.name}
                            {(nameCount.get(m.name) ?? 0) > 1 && <span className="text-slate-500"> · {m.team}</span>}
                          </button>
                          {m.url && (
                            <a
                              href={m.url}
                              target="_blank"
                              rel="noopener noreferrer"
                              aria-label={`Open ${m.name} in the tool`}
                              className="shrink-0 text-slate-500 hover:text-indigo-300"
                            >
                              <ExternalLink className="w-3.5 h-3.5" />
                            </a>
                          )}
                        </div>
                      </td>
                      <td className="py-2 px-2">
                        {/* Recorrentes junto da base, novos depois; a ponta da barra é arredondada */}
                        <div aria-hidden="true" className="flex h-2 gap-0.5" style={{ width: `${(total / max) * 100}%` }}>
                          {m.recurring > 0 && (
                            <div
                              className={`${SERIES.recurring.swatch} ${m.new > 0 ? "" : "rounded-r"}`}
                              style={{ flex: `${m.recurring} 1 0` }}
                            />
                          )}
                          {m.new > 0 && (
                            <div className={`${SERIES.new.swatch} rounded-r`} style={{ flex: `${m.new} 1 0` }} />
                          )}
                        </div>
                      </td>
                      <td className="py-2 pl-2 text-right tabular-nums text-slate-200">{m.recurring}</td>
                      <td className="py-2 pl-2 text-right tabular-nums text-slate-200">{m.new}</td>
                      <td className="py-2 pl-2 text-right tabular-nums text-slate-400">{m.open}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="flex items-center justify-between gap-3 text-[11px] text-slate-500">
            <span>Select an epic to filter the whole page.</span>
            {modules.length > VISIBLE && (
              <button
                type="button"
                onClick={() => setShowAll(!showAll)}
                className="text-indigo-300 hover:text-indigo-200"
              >
                {showAll ? "Show fewer" : `Show all ${modules.length}`}
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
}
