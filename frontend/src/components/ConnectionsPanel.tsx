"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  KeyRound,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  Webhook,
} from "lucide-react";
import { ConnectorInfo, SavedConnection } from "@/types/api";
import {
  Notice,
  REMOVED_AT_SOURCE_HINT,
  describeSync,
  intervalLabel,
  syncSummary,
  timeAgo,
  timeUntil,
} from "@/lib/sync";
import { deleteConnection, fetchConnections, fetchConnectors, syncConnection } from "@/lib/api";
import { ConnectionEditor } from "./ConnectionEditor";
import { ConnectionWebhook } from "./ConnectionWebhook";

interface ConnectionsPanelProps {
  onSyncComplete: () => void;
  // Muda quando um sync agendado ou webhook trouxe dados novos
  sourceChanges: number;
}

// Enquanto algum sync roda, a lista é recarregada neste intervalo
const POLL_MS = 2000;

function LastSync({ connection }: { connection: SavedConnection }) {
  const last = connection.last_sync;
  if (connection.sync_running) {
    return (
      <p className="flex items-center gap-1.5 text-[11px] text-indigo-300">
        <Loader2 className="w-3 h-3 animate-spin shrink-0" />
        Syncing{connection.sync_started_at ? ` since ${timeAgo(connection.sync_started_at)}` : ""}...
      </p>
    );
  }
  if (!connection.credentials_ok) {
    return (
      <p className="flex items-center gap-1.5 text-[11px] text-amber-300">
        <KeyRound className="w-3 h-3 shrink-0" /> Credentials need to be entered again
      </p>
    );
  }
  if (!last) {
    return <p className="text-[11px] text-slate-500">Never synced</p>;
  }
  if (last.status === "error") {
    return (
      <p className="flex items-start gap-1.5 text-[11px] text-rose-300" title={last.message ?? undefined}>
        <AlertTriangle className="w-3 h-3 mt-0.5 shrink-0" />
        <span className="line-clamp-2">
          Sync failed {timeAgo(last.at)}: {last.message}
        </span>
      </p>
    );
  }
  return (
    <p
      className="flex items-center gap-1.5 text-[11px] text-slate-400"
      title={`${new Date(last.at).toLocaleString()}${last.message ? ` - ${last.message}` : ""}`}
    >
      <CheckCircle2 className="w-3 h-3 text-emerald-400 shrink-0" />
      Synced {timeAgo(last.at)} · {syncSummary(last)}
    </p>
  );
}

function Schedule({ connection }: { connection: SavedConnection }) {
  const { interval_minutes, scheduler_enabled, next_run_at } = connection.schedule;
  let text: string;
  if (!scheduler_enabled) {
    text = "Automatic sync is turned off on this server";
  } else if (!interval_minutes) {
    text = "Automatic sync off";
  } else {
    text = `Auto sync: ${intervalLabel(interval_minutes).toLowerCase()}`;
    if (next_run_at && !connection.sync_running) text += ` · next ${timeUntil(next_run_at)}`;
  }
  return (
    <p className="flex items-center gap-1.5 text-[11px] text-slate-500">
      <Clock className="w-3 h-3 shrink-0" />
      {text}
      {connection.needs_full_sync && (
        <span className="text-slate-400"> · next sync is a full one (mapping or filter changed)</span>
      )}
    </p>
  );
}

export function ConnectionsPanel({ onSyncComplete, sourceChanges }: ConnectionsPanelProps) {
  const [connectors, setConnectors] = useState<ConnectorInfo[] | null>(null);
  const [connections, setConnections] = useState<SavedConnection[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);

  // "new" abre o formulário de nova conexão; um id abre a edição
  const [editing, setEditing] = useState<string | null>(null);
  const [webhookOpen, setWebhookOpen] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);

  // Syncs que a tela está acompanhando: quando terminam, mostra o resultado e atualiza o dashboard
  const watching = useRef<Set<string>>(new Set());
  const onSyncCompleteRef = useRef(onSyncComplete);
  useEffect(() => {
    onSyncCompleteRef.current = onSyncComplete;
  }, [onSyncComplete]);

  const applyList = useCallback((list: SavedConnection[]) => {
    let finished: SavedConnection | null = null;
    for (const c of list) {
      if (c.sync_running) {
        watching.current.add(c.id);
      } else if (watching.current.delete(c.id) && c.last_sync) {
        finished = c;
      }
    }
    setConnections(list);
    if (finished?.last_sync) {
      setNotice(describeSync(finished.name, finished.last_sync));
      onSyncCompleteRef.current();
    }
  }, []);

  const reload = useCallback(
    () =>
      fetchConnections()
        .then(applyList)
        .catch((err) => setLoadError(err instanceof Error ? err.message : "Failed to load connections.")),
    [applyList]
  );

  useEffect(() => {
    Promise.all([fetchConnectors(), fetchConnections()])
      .then(([connectorList, connectionList]) => {
        setConnectors(connectorList);
        applyList(connectionList);
        if (connectionList.length === 0) setEditing("new");
      })
      .catch((err) => setLoadError(err instanceof Error ? err.message : "Failed to load connections."));
  }, [applyList]);

  // Sync agendado ou webhook: mostra o novo "Last sync" sem esperar uma ação na tela
  const seenChanges = useRef(sourceChanges);
  useEffect(() => {
    if (sourceChanges === seenChanges.current) return;
    seenChanges.current = sourceChanges;
    reload();
  }, [sourceChanges, reload]);

  const anyRunning = connections.some((c) => c.sync_running);
  useEffect(() => {
    if (!anyRunning) return;
    const timer = setInterval(reload, POLL_MS);
    return () => clearInterval(timer);
  }, [anyRunning, reload]);

  if (loadError) {
    return <p className="text-xs text-rose-400">{loadError}</p>;
  }
  if (!connectors) {
    return (
      <p className="text-xs text-slate-400 flex items-center gap-2">
        <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading connections...
      </p>
    );
  }

  const replace = (updated: SavedConnection) =>
    setConnections((list) => list.map((c) => (c.id === updated.id ? updated : c)));

  const finishEditing = (result: Notice) => {
    setEditing(null);
    setNotice(result);
    reload();
    onSyncComplete();
  };

  const runSync = async (connection: SavedConnection, full = false) => {
    setNotice(null);
    try {
      const { started, connection: updated } = await syncConnection(connection.id, full);
      watching.current.add(connection.id);
      replace(updated);
      if (!started) {
        setNotice({ tone: "ok", message: `A sync of "${connection.name}" is already running.` });
      }
    } catch (err) {
      setNotice({
        tone: "error",
        message: `"${connection.name}" sync failed: ${err instanceof Error ? err.message : "unknown error"}`,
      });
      reload();
    }
  };

  const remove = async (connection: SavedConnection) => {
    setConfirmDelete(null);
    try {
      await deleteConnection(connection.id);
      setNotice({
        tone: "ok",
        message: `Removed "${connection.name}". Its ${connection.ticket_count} tickets stay on the board.`,
      });
    } catch (err) {
      setNotice({ tone: "error", message: err instanceof Error ? err.message : "Could not remove the connection." });
    }
    reload();
  };

  return (
    <section aria-label="Connections" className="space-y-3">
      {connections.length > 0 && (
        <ul className="divide-y divide-slate-800 rounded-xl border border-slate-800 bg-slate-950">
          {connections.map((c) =>
            editing === c.id ? (
              <li key={c.id} className="p-2">
                <ConnectionEditor
                  connectors={connectors}
                  existing={c}
                  onDone={finishEditing}
                  onCancel={() => setEditing(null)}
                />
              </li>
            ) : (
              <li key={c.id} className="px-4 py-3 space-y-3">
                <div className="flex flex-col sm:flex-row sm:items-center gap-3">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-white truncate">{c.name}</span>
                      <span className="text-[11px] px-2 py-0.5 rounded border border-slate-700 bg-slate-800 text-slate-300">
                        {c.provider_label}
                      </span>
                      <span className="text-[11px] text-slate-500">
                        {c.ticket_count} ticket{c.ticket_count === 1 ? "" : "s"} on the board
                      </span>
                      {c.removed_count > 0 && (
                        <span
                          title={REMOVED_AT_SOURCE_HINT}
                          className="text-[11px] px-2 py-0.5 rounded border border-amber-500/30 bg-amber-500/10 text-amber-300"
                        >
                          {c.removed_count} removed at source
                        </span>
                      )}
                      {c.webhook.enabled && (
                        <span className="text-[11px] px-2 py-0.5 rounded border border-indigo-500/30 bg-indigo-500/10 text-indigo-300">
                          Webhook on
                        </span>
                      )}
                    </div>
                    <LastSync connection={c} />
                    <Schedule connection={c} />
                  </div>

                  {confirmDelete === c.id ? (
                    <div className="flex flex-wrap items-center gap-2 text-xs" role="alertdialog" aria-label="Confirm removal">
                      <span className="text-slate-300">Remove this connection? Imported tickets stay.</span>
                      <button
                        type="button"
                        onClick={() => remove(c)}
                        className="px-3 py-1.5 rounded-lg font-semibold bg-rose-600 hover:bg-rose-500 text-white"
                      >
                        Remove
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDelete(null)}
                        className="px-3 py-1.5 rounded-lg text-slate-400 hover:text-slate-200"
                      >
                        Keep
                      </button>
                    </div>
                  ) : (
                    <div className="flex items-center gap-1.5 self-end sm:self-auto">
                      <button
                        type="button"
                        onClick={() => runSync(c)}
                        disabled={c.sync_running || !c.credentials_ok}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white transition-colors disabled:opacity-50"
                      >
                        {c.sync_running ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <RefreshCw className="w-3.5 h-3.5" />
                        )}
                        {c.sync_running ? "Syncing..." : "Sync now"}
                      </button>
                      <button
                        type="button"
                        onClick={() => runSync(c, true)}
                        disabled={c.sync_running || !c.credentials_ok}
                        title="Fetch every ticket again with its status history and check for tickets removed in the tool"
                        className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-slate-700 bg-slate-800 hover:bg-slate-700 text-slate-100 transition-colors disabled:opacity-50"
                      >
                        Full resync
                      </button>
                      <button
                        type="button"
                        onClick={() => setWebhookOpen(webhookOpen === c.id ? null : c.id)}
                        aria-expanded={webhookOpen === c.id}
                        aria-label={`Webhook for ${c.name}`}
                        title="Webhook"
                        className={`p-2 rounded-lg hover:bg-slate-800 ${
                          webhookOpen === c.id ? "text-indigo-300" : "text-slate-400 hover:text-slate-100"
                        }`}
                      >
                        <Webhook className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setEditing(c.id);
                          setNotice(null);
                        }}
                        aria-label={`Edit ${c.name}`}
                        title="Edit"
                        className="p-2 rounded-lg text-slate-400 hover:text-slate-100 hover:bg-slate-800"
                      >
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDelete(c.id)}
                        aria-label={`Remove ${c.name}`}
                        title="Remove"
                        className="p-2 rounded-lg text-slate-400 hover:text-rose-300 hover:bg-slate-800"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  )}
                </div>

                {webhookOpen === c.id && (
                  <div className="pt-3 border-t border-slate-800/60">
                    <ConnectionWebhook connection={c} onChange={replace} />
                  </div>
                )}
              </li>
            )
          )}
        </ul>
      )}

      <div aria-live="polite" className="text-xs">
        {notice && (
          <p className={notice.tone === "ok" ? "text-emerald-400 font-medium" : "text-rose-400 font-medium"}>
            {notice.message}
          </p>
        )}
      </div>

      {editing === "new" ? (
        <ConnectionEditor connectors={connectors} onDone={finishEditing} onCancel={() => setEditing(null)} />
      ) : (
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={() => {
              setEditing("new");
              setNotice(null);
            }}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-xs font-semibold border border-slate-700 bg-slate-800 hover:bg-slate-700 text-slate-100 transition-colors"
          >
            <Plus className="w-3.5 h-3.5" /> Add connection
          </button>
          {connections.length === 0 && (
            <p className="text-[11px] text-slate-500">
              No tools connected yet. Connect Jira, GitHub, Azure DevOps or Trello to bring their tickets here.
            </p>
          )}
        </div>
      )}
    </section>
  );
}
