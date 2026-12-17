import { SERIES } from "@/lib/series";

// Legenda de novos e recorrentes: a mesma no gráfico semanal e na lista de epics
export function SeriesLegend() {
  return (
    <ul className="flex items-center gap-4 text-xs text-slate-400">
      {[SERIES.new, SERIES.recurring].map((series) => (
        <li key={series.label} className="flex items-center gap-1.5">
          <span aria-hidden="true" className={`w-2.5 h-2.5 rounded-sm ${series.swatch}`} />
          {series.label}
        </li>
      ))}
    </ul>
  );
}
