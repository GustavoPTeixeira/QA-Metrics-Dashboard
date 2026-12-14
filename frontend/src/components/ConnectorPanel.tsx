"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Eye, Loader2, RefreshCw } from "lucide-react";
import {
  CanonicalStatus,
  ConnectorConfigField,
  ConnectorInfo,
  ConnectorPreview,
} from "@/types/api";
import { fetchConnectors, previewConnector, syncConnector } from "@/lib/api";

interface ConnectorPanelProps {
  onSyncComplete: () => void;
}

const STATUS_OPTIONS: CanonicalStatus[] = ["Open", "In Progress", "Resolved", "Closed"];

const INPUT_CLASS =
  "w-full px-3 py-2 rounded-lg bg-slate-900 border border-slate-800 text-xs text-white placeholder:text-slate-600 focus:outline-none focus:border-indigo-500";

function inputType(field: ConnectorConfigField): string {
  if (field.format === "password") return "password";
  if (field.format === "email") return "email";
  return "text";
}

export function ConnectorPanel({ onSyncComplete }: ConnectorPanelProps) {
  const [connectors, setConnectors] = useState<ConnectorInfo[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [provider, setProvider] = useState<string | null>(null);

  // Por ferramenta, para não perder o que foi digitado ao trocar de aba.
  // Só em memória: credenciais salvas no servidor chegam no M2.
  const [configs, setConfigs] = useState<Record<string, Record<string, string>>>({});
  const [overrides, setOverrides] = useState<Record<string, Record<string, CanonicalStatus>>>({});
  const [previews, setPreviews] = useState<Record<string, ConnectorPreview>>({});

  const [busy, setBusy] = useState<"preview" | "sync" | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchConnectors()
      .then((list) => {
        setConnectors(list);
        setProvider((current) => current ?? list[0]?.provider ?? null);
      })
      .catch((err) => setLoadError(err instanceof Error ? err.message : "Failed to load connectors."));
  }, []);

  const connector = connectors.find((c) => c.provider === provider);
  if (loadError) {
    return <p className="text-xs text-rose-400">{loadError}</p>;
  }
  if (!connector || !provider) {
    return (
      <p className="text-xs text-slate-400 flex items-center gap-2">
        <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading connectors...
      </p>
    );
  }

  const config = configs[provider] ?? {};
  const statusOverrides = overrides[provider] ?? {};
  const preview = previews[provider];
  const pendingChanges = Object.keys(statusOverrides).length;
  const required = new Set(connector.config_schema.required ?? []);

  const requestBody = () => ({
    config: Object.fromEntries(
      Object.keys(connector.config_schema.properties).map((name) => [name, config[name]?.trim() || null])
    ),
    mapping: pendingChanges ? { status_map: statusOverrides } : undefined,
  });

  const run = async (action: "preview" | "sync") => {
    setBusy(action);
    setMessage(null);
    setError(null);
    try {
      if (action === "preview") {
        const result = await previewConnector(provider, requestBody());
        setPreviews((prev) => ({ ...prev, [provider]: result }));
      } else {
        const result = await syncConnector(provider, requestBody());
        setMessage(
          `Synced ${result.synced_total} tickets from ${connector.label} (${result.created} new, ${result.updated} updated).`
        );
        onSyncComplete();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : `${action === "sync" ? "Sync" : "Preview"} failed.`);
    } finally {
      setBusy(null);
    }
  };

  const setOverride = (raw: string, status: CanonicalStatus) => {
    setOverrides((prev) => ({ ...prev, [provider]: { ...prev[provider], [raw]: status } }));
  };

  const bugCount = preview?.types.Bug ?? 0;

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        run("preview");
      }}
      className="p-4 rounded-xl bg-slate-950 border border-slate-800 space-y-4"
    >
      <div className="flex flex-wrap items-center gap-2" role="tablist" aria-label="Tool">
        {connectors.map((c) => (
          <button
            type="button"
            role="tab"
            key={c.provider}
            aria-selected={provider === c.provider}
            onClick={() => {
              setProvider(c.provider);
              setMessage(null);
              setError(null);
            }}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
              provider === c.provider
                ? "bg-indigo-600/20 text-indigo-300 border-indigo-500/40"
                : "bg-slate-900 text-slate-400 border-slate-800 hover:text-slate-200"
            }`}
          >
            {c.label}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        {Object.entries(connector.config_schema.properties).map(([name, field]) => {
          const id = `connector-${provider}-${name}`;
          return (
            <div key={name} className="space-y-1">
              <label htmlFor={id} className="block text-[11px] font-medium text-slate-400">
                {field.title ?? name}
                {required.has(name) && <span className="text-rose-400"> *</span>}
              </label>
              <input
                id={id}
                required={required.has(name)}
                type={inputType(field)}
                autoComplete={field.format === "password" ? "off" : undefined}
                placeholder={field.placeholder}
                value={config[name] ?? ""}
                onChange={(e) =>
                  setConfigs((prev) => ({ ...prev, [provider]: { ...prev[provider], [name]: e.target.value } }))
                }
                className={INPUT_CLASS}
              />
            </div>
          );
        })}
      </div>

      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <p className="text-[11px] text-slate-500">
          Preview first: nothing is saved until you sync. Credentials are only kept in this browser tab.
        </p>
        <div className="flex items-center gap-2 self-end sm:self-auto">
          <button
            type="submit"
            disabled={busy !== null}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-xs font-semibold border border-slate-700 bg-slate-800 hover:bg-slate-700 text-slate-100 transition-colors disabled:opacity-50"
          >
            {busy === "preview" ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : preview ? (
              <RefreshCw className="w-3.5 h-3.5" />
            ) : (
              <Eye className="w-3.5 h-3.5" />
            )}
            {preview
              ? `Refresh preview${pendingChanges ? ` (${pendingChanges} mapping change${pendingChanges > 1 ? "s" : ""})` : ""}`
              : "Preview mapping"}
          </button>
          <button
            type="button"
            disabled={busy !== null}
            onClick={(e) => {
              // Mesmo fluxo de validação nativa do formulário antes de gravar
              if (e.currentTarget.form?.reportValidity()) run("sync");
            }}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white transition-colors disabled:opacity-50"
          >
            {busy === "sync" && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            {busy === "sync" ? "Syncing..." : "Sync tickets"}
          </button>
        </div>
      </div>

      <div aria-live="polite" className="text-xs">
        {message && <p className="text-emerald-400 font-medium">{message}</p>}
        {error && <p className="text-rose-400 font-medium">{error}</p>}
      </div>

      {preview && (
        <section aria-label="Mapping preview" className="space-y-3 pt-3 border-t border-slate-800">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-semibold text-white">{preview.fetched} tickets found</span>
            <span className="text-slate-600">·</span>
            <span className={bugCount ? "text-slate-300" : "text-amber-400"}>
              {bugCount} counted as bugs
            </span>
            {Object.entries(preview.types)
              .filter(([type]) => type !== "Bug")
              .map(([type, count]) => (
                <span key={type} className="text-slate-500">
                  · {count} {type}
                </span>
              ))}
          </div>

          {preview.warnings.length > 0 ? (
            <ul className="space-y-1.5">
              {preview.warnings.map((w) => (
                <li key={w} className="flex items-start gap-2 text-xs text-amber-300">
                  <AlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" />
                  {w}
                </li>
              ))}
            </ul>
          ) : (
            <p className="flex items-center gap-2 text-xs text-emerald-400">
              <CheckCircle2 className="w-3.5 h-3.5" /> Every status is mapped.
            </p>
          )}

          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-800 uppercase text-[11px] text-slate-400">
                  <th className="py-2 pr-4 font-semibold">Status in {connector.label}</th>
                  <th className="py-2 px-3 text-right font-semibold">Tickets</th>
                  <th className="py-2 pl-4 font-semibold">Counts as</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {preview.statuses.map((row) => {
                  const unmapped = row.mapped_by === "default" && !statusOverrides[row.raw];
                  const selected = statusOverrides[row.raw] ?? (row.mapped === "Mixed" ? "" : row.mapped);
                  return (
                    <tr key={row.raw} className={unmapped ? "bg-amber-500/5" : undefined}>
                      <td className="py-2 pr-4 text-slate-200">
                        {row.raw}
                        {unmapped && <span className="ml-2 text-[11px] text-amber-400">not mapped</span>}
                        {row.mapped_by === "label" && (
                          <span className="ml-2 text-[11px] text-slate-500">moved by labels</span>
                        )}
                      </td>
                      <td className="py-2 px-3 text-right font-mono text-slate-400">{row.count}</td>
                      <td className="py-2 pl-4">
                        <select
                          aria-label={`Map "${row.raw}" to`}
                          value={selected}
                          onChange={(e) => setOverride(row.raw, e.target.value as CanonicalStatus)}
                          className="px-2 py-1 rounded-md bg-slate-900 border border-slate-800 text-xs text-white focus:outline-none focus:border-indigo-500"
                        >
                          {row.mapped === "Mixed" && !statusOverrides[row.raw] && (
                            <option value="">Mixed</option>
                          )}
                          {STATUS_OPTIONS.map((s) => (
                            <option key={s} value={s}>
                              {s}
                            </option>
                          ))}
                        </select>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {pendingChanges > 0 && (
            <p className="text-[11px] text-slate-500">
              Mapping changes apply to the next preview and sync. Saving them per team comes with saved connections.
            </p>
          )}
        </section>
      )}
    </form>
  );
}
