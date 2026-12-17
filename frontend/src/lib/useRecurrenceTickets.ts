import { useCallback, useEffect, useState } from "react";
import { fetchRecurrenceTickets } from "@/lib/api";
import { RecurrenceKind, RecurrenceTicket } from "@/types/api";

// Tickets por página; "Show more" traz a próxima
export const TICKETS_PAGE = 50;

interface Loaded {
  key: string;
  items: RecurrenceTicket[];
  total: number;
  error: string | null;
}

function message(err: unknown): string {
  return err instanceof Error ? err.message : "Failed to load the ticket list.";
}

// Lista de uma aba (novos, recorrentes ou duplicatas) com os filtros da tela, em páginas.
// Filtros, aba ou recarga novos: volta para a primeira página.
export function useRecurrenceTickets(params: string | null, kind: RecurrenceKind, reloadCount: number) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const key = params === null ? null : `${params}&kind=${kind}#${reloadCount}`;

  useEffect(() => {
    if (params === null) return;
    // Descarta a resposta se os filtros ou a aba mudaram antes dela chegar
    let cancelled = false;
    const requestKey = `${params}&kind=${kind}#${reloadCount}`;
    fetchRecurrenceTickets(params, kind, 0, TICKETS_PAGE)
      .then((page) => {
        if (!cancelled) setLoaded({ key: requestKey, items: page.items, total: page.total, error: null });
      })
      .catch((err) => {
        if (!cancelled) setLoaded({ key: requestKey, items: [], total: 0, error: message(err) });
      });
    return () => {
      cancelled = true;
    };
  }, [params, kind, reloadCount]);

  const current = key !== null && loaded?.key === key ? loaded : null;

  const loadMore = useCallback(() => {
    if (!current || params === null) return;
    setLoadingMore(true);
    fetchRecurrenceTickets(params, kind, current.items.length, TICKETS_PAGE)
      // Só junta se a lista ainda é a mesma: os filtros podem ter mudado no meio
      .then((page) =>
        setLoaded((l) => {
          if (!l || l.key !== current.key) return l;
          const seen = new Set(l.items.map((t) => t.id));
          return { ...l, items: [...l.items, ...page.items.filter((t) => !seen.has(t.id))], total: page.total };
        })
      )
      .catch((err) => setLoaded((l) => (l && l.key === current.key ? { ...l, error: message(err) } : l)))
      .finally(() => setLoadingMore(false));
  }, [current, params, kind]);

  return {
    // Enquanto a lista nova não chega, a anterior fica na tela, esmaecida
    items: loaded?.items ?? [],
    total: loaded?.total ?? 0,
    error: current?.error ?? null,
    isLoading: key !== null && !current,
    loadingMore,
    loadMore,
  };
}
