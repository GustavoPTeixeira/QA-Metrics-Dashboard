import { useEffect, useState } from "react";
import { fetchRecurrenceSummary } from "@/lib/api";
import { RecurrenceSummary } from "@/types/api";

interface Settled {
  key: string;
  error: string | null;
}

// Carrega os números de novos e recorrentes dos filtros (params vem de recurrenceParams).
// params null: ainda não dá para pedir (período inválido ou data de hoje ainda desconhecida).
// Os dados anteriores continuam na tela até a nova resposta chegar.
export function useRecurrenceSummary(params: string | null, reloadCount: number) {
  const [summary, setSummary] = useState<RecurrenceSummary | null>(null);
  const [settled, setSettled] = useState<Settled | null>(null);
  const key = params === null ? null : `${params}#${reloadCount}`;

  useEffect(() => {
    if (params === null) return;
    // Descarta a resposta se os filtros mudaram antes dela chegar
    let cancelled = false;
    const requestKey = `${params}#${reloadCount}`;
    fetchRecurrenceSummary(params)
      .then((data) => {
        if (cancelled) return;
        setSummary(data);
        setSettled({ key: requestKey, error: null });
      })
      .catch((err) => {
        if (cancelled) return;
        setSettled({
          key: requestKey,
          error: err instanceof Error ? err.message : "Failed to load new and recurring counts.",
        });
      });
    return () => {
      cancelled = true;
    };
  }, [params, reloadCount]);

  return {
    summary,
    isLoading: key !== null && settled?.key !== key,
    error: key !== null && settled?.key === key ? settled.error : null,
  };
}
