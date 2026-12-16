import { useEffect, useRef } from "react";
import { fetchConnections } from "@/lib/api";
import { SavedConnection } from "@/types/api";

// De quanto em quanto tempo olha se um sync agendado ou um webhook trouxe dados novos
const CHECK_EVERY_MS = 60_000;

// Muda quando um sync termina, um webhook chega ou uma conexão é criada/apagada
export function sourceSignature(connections: SavedConnection[]): string {
  return connections
    .map((c) => `${c.id}:${c.last_sync?.at ?? ""}:${c.webhook.last_received_at ?? ""}`)
    .sort()
    .join("|");
}

/**
 * Chama onChange quando os dados das ferramentas mudaram sem ação na tela
 * (sync agendado ou webhook). Só consulta com a aba visível e confere de novo
 * quando ela volta a ficar visível. Erros são ignorados (ex.: proxy sem
 * INGEST_API_KEY): a próxima consulta tenta de novo.
 */
export function useSourceChanges(onChange: () => void, everyMs: number = CHECK_EVERY_MS) {
  const onChangeRef = useRef(onChange);
  useEffect(() => {
    onChangeRef.current = onChange;
  }, [onChange]);

  useEffect(() => {
    let cancelled = false;
    let lastSignature: string | null = null;

    const check = () => {
      if (document.visibilityState !== "visible") return;
      fetchConnections()
        .then((list) => {
          if (cancelled) return;
          const signature = sourceSignature(list);
          // A primeira leitura só guarda a referência
          if (lastSignature !== null && signature !== lastSignature) onChangeRef.current();
          lastSignature = signature;
        })
        .catch(() => {});
    };

    check();
    const timer = setInterval(check, everyMs);
    document.addEventListener("visibilitychange", check);
    return () => {
      cancelled = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [everyMs]);
}
