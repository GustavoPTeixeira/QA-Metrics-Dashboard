"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle } from "lucide-react";
import {
  API_BASE_URL,
  checkApiHealth,
  fetchBoardTickets,
  fetchConnections,
  recurrenceParams,
} from "@/lib/api";
import { periodError, resolvePeriod, useTodayUtc } from "@/lib/period";
import { useRecurrenceSummary } from "@/lib/useRecurrenceSummary";
import { useSourceChanges } from "@/lib/useSourceChanges";
import { BoardTicket, RecurrenceKind, SavedConnection } from "@/types/api";
import { DEFAULT_FILTERS, FilterBar, HomeFilters } from "@/components/FilterBar";
import { RecurrenceCounters } from "@/components/RecurrenceCounters";
import { WeeklyTrend } from "@/components/WeeklyTrend";
import { ProblemAreas } from "@/components/ProblemAreas";
import { RecurrenceTickets } from "@/components/RecurrenceTickets";
import { NoTicketsYet } from "@/components/NoTicketsYet";
import { Header } from "@/components/Header";
import { BoardExplorer } from "@/components/BoardExplorer";

interface LoadResult {
  healthy: boolean;
  // null quando a carga falhou: a tela mantém o board anterior
  tickets: BoardTicket[] | null;
  error: string | null;
}

async function loadBoard(): Promise<LoadResult> {
  const healthy = await checkApiHealth();
  if (!healthy) {
    return {
      healthy,
      tickets: null,
      error: `Cannot reach FastAPI backend at ${API_BASE_URL}. Make sure uvicorn is running.`,
    };
  }
  try {
    return { healthy, tickets: await fetchBoardTickets(25), error: null };
  } catch (err) {
    return {
      healthy,
      tickets: null,
      error: err instanceof Error ? err.message : "Failed to load the tickets.",
    };
  }
}

export default function DashboardPage() {
  // Cada incremento pede uma nova carga (Refresh, sync pela tela, sync agendado, webhook)
  const [reloadCount, setReloadCount] = useState(0);
  // Avisa o painel de conexões que um sync agendado ou webhook mudou os dados
  const [sourceChanges, setSourceChanges] = useState(0);

  const [tickets, setTickets] = useState<BoardTicket[] | null>(null);
  // Resultado da última carga concluída e de qual pedido ela era
  const [settled, setSettled] = useState<(Omit<LoadResult, "tickets"> & { count: number }) | null>(null);

  const isLoading = settled?.count !== reloadCount;
  const apiHealthy = settled?.healthy ?? null;
  const error = isLoading ? null : settled?.error ?? null;

  useEffect(() => {
    // Descarta a resposta se outro Refresh pediu uma carga nova antes dela chegar
    let cancelled = false;
    loadBoard().then((result) => {
      if (cancelled) return;
      if (result.tickets) setTickets(result.tickets);
      setSettled({ count: reloadCount, healthy: result.healthy, error: result.error });
    });
    return () => {
      cancelled = true;
    };
  }, [reloadCount]);

  const reload = useCallback(() => setReloadCount((n) => n + 1), []);

  // Sync agendado ou webhook: atualiza a tela e o painel de conexões sem recarregar a página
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

  // Painel de conexões do board; a tela vazia também abre
  const [connectionsOpen, setConnectionsOpen] = useState(false);
  const boardRef = useRef<HTMLDivElement>(null);
  const openConnections = () => {
    setConnectionsOpen(true);
    boardRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  // Nenhum ticket de nenhuma ferramenta: no lugar dos números, o convite para conectar
  const noTickets = tickets !== null && tickets.length === 0;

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

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      <Header apiHealthy={apiHealthy} isLoading={isLoading} onRefresh={reload} />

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

        {noTickets ? (
          <NoTicketsYet onOpenConnections={openConnections} />
        ) : (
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
        )}

        {/* Board e conexões: os filtros acima não valem aqui */}
        {isLoading && !tickets ? (
          <div aria-hidden="true" className="h-64 rounded-xl bg-slate-900 border border-slate-800 animate-pulse" />
        ) : (
          tickets && (
            // Margem do cabeçalho fixo ao rolar até as conexões
            <div ref={boardRef} className="scroll-mt-24">
              <BoardExplorer
                tickets={tickets}
                onSyncComplete={reload}
                sourceChanges={sourceChanges}
                connectionsOpen={connectionsOpen}
                onConnectionsOpenChange={setConnectionsOpen}
              />
            </div>
          )
        )}
      </main>
    </div>
  );
}
