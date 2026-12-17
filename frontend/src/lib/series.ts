// Cores de novos e recorrentes: as mesmas nos contadores, no gráfico semanal e nas epics.
// Validadas contra o fundo dos cartões (slate-900): contraste e separação para daltonismo ok.
// Vermelho e verde ficam só para status.
export const SERIES = {
  new: { label: "New", swatch: "bg-[#338ced]" },
  recurring: { label: "Recurring", swatch: "bg-[#e76624]" },
} as const;
