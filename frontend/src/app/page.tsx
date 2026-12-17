"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle } from "lucide-react";
import {
  API_BASE_URL,
  checkApiHealth,
  fetchBoardTickets,
  fetchConnections,
  fetchDashboardHeatmap,
  fetchDashboardKPIs,
  fetchQuarantineCandidates,
  recurrenceParams,
} from "@/lib/api";
import { periodError, resolvePeriod, useTodayUtc } from "@/lib/period";
import { useRecurrenceSummary } from "@/lib/useRecurrenceSummary";
import { useSourceChanges } from "@/lib/useSourceChanges";
import {
  BoardTicket,
  DashboardKPIsResponse,
  HeatmapResponse,
  QuarantineCandidate,
  RecurrenceKind,
  SavedConnection,
} from "@/types/api";
import { DEFAULT_FILTERS, FilterBar, HomeFilters } from "@/components/FilterBar";
import { RecurrenceCounters } from "@/components/RecurrenceCounters";
import { WeeklyTrend } from "@/components/WeeklyTrend";
import { ProblemAreas } from "@/components/ProblemAreas";
import { RecurrenceTickets } from "@/components/RecurrenceTickets";
import { Header } from "@/components/Header";
import { KpiGrid } from "@/components/KpiGrid";
import { RiskHeatmap } from "@/components/RiskHeatmap";
import { QuarantineTable } from "@/components/QuarantineTable";
import { BoardExplorer } from "@/components/BoardExplorer";

interface DashboardData {
  kpis: DashboardKPIsResponse;
  heatmap: HeatmapResponse;
  quarantine: QuarantineCandidate[];
  tickets: BoardTicket[];
}

interface LoadResult {
  healthy: boolean;
  // null quando a carga falhou: a tela mantém os dados anteriores
  data: DashboardData | null;
  error: string | null;
}

async function loadDashboard(days: number): Promise<LoadResult> {
  const healthy = await checkApiHealth();
  if (!healthy) {
    return {
      healthy,
      data: null,
      error: `Cannot reach FastAPI backend at ${API_BASE_URL}. Make sure uvicorn is running.`,
    };
  }
  try {
    const [kpis, heatmap, quarantine, tickets] = await Promise.all([
      fetchDashboardKPIs(days),
      fetchDashboardHeatmap(days),
      fetchQuarantineCandidates(days),
      fetchBoardTickets(25),
    ]);
    return { healthy, data: { kpis, heatmap, quarantine, tickets }, error: null };
  } catch (err) {
    return {
      healthy,
      data: null,
      error: err instanceof Error ? err.message : "Failed to load telemetry data.",
    };
  }
}

export default function DashboardPage() {
  const [windowDays, setWindowDays] = useState<number>(60);
  // Cada incremento pede uma nova carga (Refresh, sync pela tela, sync agendado, webhook)
  const [reloadCount, setReloadCount] = useState(0);
  // Avisa o painel de conexões que um sync agendado ou webhook mudou os dados
  const [sourceChanges, setSourceChanges] = useState(0);

  const [data, setData] = useState<DashboardData | null>(null);
  // Resultado da última carga concluída e de qual pedido ela era
  const [settled, setSettled] = useState<(Omit<LoadResult, "data"> & { key: string }) | null>(null);

  const requestKey = `${windowDays}:${reloadCount}`;
  const isLoading = settled?.key !== requestKey;
  const apiHealthy = settled?.healthy ?? null;
  const error = isLoading ? null : settled?.error ?? null;

  useEffect(() => {
    // Descarta a resposta se o pedido mudou antes dela chegar (troca rápida de janela)
    let cancelled = false;
    loadDashboard(windowDays).then((result) => {
      if (cancelled) return;
      if (result.data) setData(result.data);
      setSettled({ key: requestKey, healthy: result.healthy, error: result.error });
    });
    return () => {
      cancelled = true;
    };
  }, [windowDays, requestKey]);

  const reload = useCallback(() => setReloadCount((n) => n + 1), []);

  // Sync agendado ou webhook: atualiza board, KPIs e o painel de conexões sem recarregar a página
  useSourceChanges(
    useCallback(() => {
      setReloadCount((n) => n + 1);
      setSourceChanges((n) => n + 1);
    }, [])
  );

  // Filtros de novos e recorrentes: período, time, tipo e epic
  const [filters, setFilters] = useState<HomeFilters>(DEFAULT_FILTERS);
  const [connections, setConnections] = useState<SavedConnection[]>([]);
  const today = useTodayUtc();
  const range = today ? resolvePeriod(filters.period, today) : null;
  const rangeError = range ? periodError(range) : null;
  const params =
    range && !rangeError
      ? recurrenceParams({
          from: range.from,
          to: range.to,
          type: filters.issueType,
          connectionId: filters.connectionId,
          moduleId: filters.module?.id ?? null,
        })
      : null;
  const recurrence = useRecurrenceSummary(params, reloadCount);
  // Aba das listas; os contadores também escolhem a aba
  const [tab, setTab] = useState<RecurrenceKind>("recurring");
  const listRef = useRef<HTMLDivElement>(null);
  const openList = (list: RecurrenceKind) => {
    setTab(list);
    listRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  // Times do filtro: as conexões salvas, recarregadas junto com o resto da tela
  useEffect(() => {
    let cancelled = false;
    fetchConnections()
      .then((list) => {
        if (cancelled) return;
        setConnections(list);
        // A conexão escolhida foi apagada: volta para todos os times
        setFilters((f) =>
          f.connectionId && !list.some((c) => c.id === f.connectionId)
            ? { ...f, connectionId: null, module: null }
            : f
        );
      })
      // Sem acesso às conexões (proxy sem a chave): o filtro de time não aparece
      .catch(() => {
        if (!cancelled) setConnections([]);
      });
    return () => {
      cancelled = true;
    };
  }, [reloadCount]);

  const kpis = data?.kpis ?? null;
  const heatmap = data?.heatmap ?? null;
  const quarantine = data?.quarantine ?? [];
  const tickets = data?.tickets ?? [];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      <Header
        windowDays={windowDays}
        onWindowChange={setWindowDays}
        apiHealthy={apiHealthy}
        isLoading={isLoading}
        onRefresh={reload}
      />

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-6">
        {error && (
          <div className="rounded-xl bg-rose-500/10 border border-rose-500/30 p-4 flex items-center gap-3 text-rose-300 text-sm">
            <AlertCircle className="w-5 h-5 shrink-0 text-rose-400" />
            <div>
              <p className="font-semibold">Backend Connection Error</p>
              <p className="text-xs text-rose-300/80 mt-0.5">{error}</p>
            </div>
          </div>
        )}

        <section aria-label="New and recurring" className="space-y-4">
          <FilterBar
            filters={filters}
            onChange={setFilters}
            range={range}
            rangeError={rangeError}
            today={today}
            connections={connections}
          />
          {/* Com a API fora do ar, o aviso acima já explica */}
          {recurrence.error && apiHealthy !== false && (
            <p className="text-xs text-rose-300">{recurrence.error}</p>
          )}
          <RecurrenceCounters
            totals={recurrence.summary?.totals ?? null}
            isLoading={recurrence.isLoading}
            onSelect={openList}
          />
          {recurrence.summary && (
            <div
              aria-busy={recurrence.isLoading}
              className={`grid grid-cols-1 lg:grid-cols-2 gap-6 transition-opacity ${
                recurrence.isLoading ? "opacity-60" : ""
              }`}
            >
              <WeeklyTrend
                weeks={recurrence.summary.weeks}
                range={{ from: recurrence.summary.from, to: recurrence.summary.to }}
              />
              <ProblemAreas
                modules={recurrence.summary.modules}
                selectedId={filters.module?.id ?? null}
                onSelect={(module) => setFilters((f) => ({ ...f, module }))}
              />
            </div>
          )}
          {recurrence.summary && (
            // Margem do cabeçalho fixo ao rolar até a lista
            <div ref={listRef} className="scroll-mt-24">
              <RecurrenceTickets
                params={params}
                reloadCount={reloadCount}
                tab={tab}
                onTabChange={setTab}
                totals={recurrence.summary.totals}
              />
            </div>
          )}
        </section>

        {isLoading && !kpis ? (
          <div className="space-y-6 animate-pulse">
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {[...Array(6)].map((_, i) => (
                <div
                  key={i}
                  className="h-36 rounded-xl bg-slate-900 border border-slate-800"
                />
              ))}
            </div>
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <div className="h-80 rounded-xl bg-slate-900 border border-slate-800" />
              <div className="h-80 rounded-xl bg-slate-900 border border-slate-800" />
            </div>
          </div>
        ) : (
          kpis &&
          heatmap && (
            <>
              <KpiGrid data={kpis} />

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <RiskHeatmap heatmap={heatmap} />
                <QuarantineTable candidates={quarantine} />
              </div>

              <BoardExplorer
                tickets={tickets}
                onSyncComplete={reload}
                sourceChanges={sourceChanges}
              />
            </>
          )
        )}
      </main>
    </div>
  );
}