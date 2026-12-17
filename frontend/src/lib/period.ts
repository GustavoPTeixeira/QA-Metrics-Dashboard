import { useSyncExternalStore } from "react";

// Período das métricas de novos e recorrentes: dias inteiros em UTC, como no backend

export const PERIOD_PRESETS = [7, 30, 90] as const;
export type PresetDays = (typeof PERIOD_PRESETS)[number];

// O backend aceita no máximo 366 dias
export const MAX_PERIOD_DAYS = 366;

export type PeriodChoice =
  | { kind: "preset"; days: PresetDays }
  | { kind: "custom"; from: string; to: string };

// Datas no formato YYYY-MM-DD, as duas incluídas no período
export interface DateRange {
  from: string;
  to: string;
}

const DAY_MS = 24 * 60 * 60 * 1000;

function parseDay(day: string): number {
  return Date.parse(`${day}T00:00:00Z`);
}

export function todayUtc(): string {
  return new Date().toISOString().slice(0, 10);
}

export function addDays(day: string, days: number): string {
  return new Date(parseDay(day) + days * DAY_MS).toISOString().slice(0, 10);
}

// Quantos dias o período tem, contando o primeiro e o último
export function daysInRange({ from, to }: DateRange): number {
  return Math.round((parseDay(to) - parseDay(from)) / DAY_MS) + 1;
}

export function resolvePeriod(choice: PeriodChoice, today: string): DateRange {
  if (choice.kind === "custom") return { from: choice.from, to: choice.to };
  return { from: addDays(today, -(choice.days - 1)), to: today };
}

// Mensagem para a tela quando o intervalo não vale; null quando vale
export function periodError(range: DateRange): string | null {
  if (!range.from || !range.to) return "Choose a start and an end date.";
  if (range.from > range.to) return "The start date must be on or before the end date.";
  if (daysInRange(range) > MAX_PERIOD_DAYS) return `Choose at most ${MAX_PERIOD_DAYS} days.`;
  return null;
}

const SHORT_DAY = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
const FULL_DAY = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  timeZone: "UTC",
});

// "Dec 1 – Dec 14, 2026"; o ano aparece nas duas pontas quando muda no meio
export function formatRange({ from, to }: DateRange): string {
  const end = FULL_DAY.format(parseDay(to));
  if (from === to) return end;
  const start = (from.slice(0, 4) === to.slice(0, 4) ? SHORT_DAY : FULL_DAY).format(parseDay(from));
  return `${start} – ${end}`;
}

// "Dec 7": um dia, sem o ano
export function formatDay(day: string): string {
  return SHORT_DAY.format(parseDay(day));
}

// O dia de hoje em UTC só existe no navegador: no HTML gerado no servidor ele é null,
// para a página não sair com a data do build
function subscribe(): () => void {
  return () => {};
}

export function useTodayUtc(): string | null {
  return useSyncExternalStore(subscribe, todayUtc, () => null);
}
