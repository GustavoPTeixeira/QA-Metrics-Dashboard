"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, KeyRound, Loader2, Pencil, Plus, RefreshCw, Trash2 } from "lucide-react";
import { ConnectorInfo, SavedConnection } from "@/types/api";
import { describeSync } from "@/lib/sync";
import { deleteConnection, fetchConnections, fetchConnectors, syncConnection } from "@/lib/api";
import { ConnectionEditor, EditorResult } from "./ConnectionEditor";

interface ConnectionsPanelProps {
  onSyncComplete: () => void;
}

function timeAgo(iso: string): string {
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days} day${days > 1 ? "s" : ""} ago`;
  return new Date(iso).toLocaleDateString();
}

function LastSync({ connection }: { connection: SavedConnection }) {
  const last = connection.last_sync;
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
      Synced {timeAgo(last.at)} · {last.total} tickets ({last.created} new, {last.updated} updated)
    </p>
  );
}

export function ConnectionsPanel({ onSyncComplete }: ConnectionsPanelProps) {
  const [connectors, setConnectors] = useState<ConnectorInfo[] | null>(null);
  const [connections, setConnections] = useState<SavedConnection[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);

  // "new" abre o formulário de nova conexão; um id abre a edição
  const [editing, setEditing] = useState<string | null>(null);
  const [syncing, setSyncing] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [notice, setNotice] = useState<EditorResult | null>(null);

  const reload = useCallback(
    () =>
      fetchConnections()
        .then(setConnections)
        .catch((err) => setLoadError(err instanceof Error ? err.message : "Failed to load connections.")),
    []
  );

  useEffect(() => {
    Promise.all([fetchConnectors(), fetchConnections()])
      .then(([connectorList, connectionList]) => {
        setConnectors(connectorList);
        setConnections(connectionList);
        if (connectionList.length === 0) setEditing("new");
      })
      .catch((err) => setLoadError(err instanceof Error ? err.message : "Failed to load connections."));
  }, []);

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

  const finishEditing = (result: EditorResult) => {
    setEditing(null);
    setNotice(result);
    reload();
    onSyncComplete();
  };

  const runSync = async (connection: SavedConnection) => {
    setSyncing(connection.id);
    setNotice(null);
    try {
      const result = await syncConnection(connection.id);
      setNotice({ tone: "ok", message: describeSync(connection.name, result) });
      onSyncComplete();
    } catch (err) {
      setNotice({
        tone: "error",
        message: `"${connection.name}" sync failed: ${err instanceof Error ? err.message : "unknown error"}`,
      });
    } finally {
      setSyncing(null);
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
              <li key={c.id} className="flex flex-col sm:flex-row sm:items-center gap-3 px-4 py-3">
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-white truncate">{c.name}</span>
                    <span className="text-[11px] px-2 py-0.5 rounded border border-slate-700 bg-slate-800 text-slate-300">
                      {c.provider_label}
                    </span>
                    <span className="text-[11px] text-slate-500">
                      {c.ticket_count} ticket{c.ticket_count === 1 ? "" : "s"} on the board
                    </span>
                  </div>
                  <LastSync connection={c} />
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
                      disabled={syncing !== null || !c.credentials_ok}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white transition-colors disabled:opacity-50"
                    >
                      {syncing === c.id ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <RefreshCw className="w-3.5 h-3.5" />
                      )}
                      {syncing === c.id ? "Syncing..." : "Sync now"}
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
        <ConnectionEditor
          connectors={connectors}
          onDone={finishEditing}
          onCancel={() => setEditing(null)}
        />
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
