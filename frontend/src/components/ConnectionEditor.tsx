"use client";

import { useState } from "react";
import { AlertTriangle, CheckCircle2, Eye, KeyRound, Loader2, RefreshCw } from "lucide-react";
import {
  CanonicalStatus,
  ConnectionMapping,
  ConnectorConfigField,
  ConnectorInfo,
  ConnectorPreview,
  SavedConnection,
} from "@/types/api";
import { Notice, SYNC_INTERVALS, intervalLabel } from "@/lib/sync";
import {
  createConnection,
  previewConnection,
  previewConnector,
  syncConnection,
  updateConnection,
} from "@/lib/api";

interface ConnectionEditorProps {
  connectors: ConnectorInfo[];
  // Ausente: nova conexão
  existing?: SavedConnection;
  onDone: (result: Notice) => void;
  onCancel: () => void;
}

const STATUS_OPTIONS: CanonicalStatus[] = ["Open", "In Progress", "Resolved", "Closed"];

// De onde vem a parte do sistema ("epic", "labels" ou "field:<nome>") e o prefixo das labels
interface ModuleChoice {
  source: string;
  prefix: string;
}

// Marcas de repetição como digitadas na tela: listas separadas por vírgula
interface RepeatMarks {
  labels: string;
  linkTypes: string;
}

const INPUT_CLASS =
  "w-full px-3 py-2 rounded-lg bg-slate-900 border border-slate-800 text-xs text-white placeholder:text-slate-600 focus:outline-none focus:border-indigo-500";

function inputType(field: ConnectorConfigField): string {
  if (field.format === "password") return "password";
  if (field.format === "email") return "email";
  return "text";
}

// Mesma normalização do backend (mapping.norm): status iguais ignorando caixa e pontuação
function normStatus(raw: string): string {
  return raw.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

// Lista digitada com vírgulas, sem itens vazios
function parseList(text: string): string[] {
  return text
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function sameList(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((item, i) => item === b[i]);
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error ? err.message : fallback;
}

export function ConnectionEditor({ connectors, existing, onDone, onCancel }: ConnectionEditorProps) {
  const [provider, setProvider] = useState(existing?.provider ?? connectors[0]?.provider);
  const [name, setName] = useState(existing?.name ?? "");
  const [syncInterval, setSyncInterval] = useState(existing?.schedule.interval_minutes ?? 30);

  // Por ferramenta, para não perder o que foi digitado ao trocar de aba
  const [configs, setConfigs] = useState<Record<string, Record<string, string>>>(() =>
    existing
      ? {
          [existing.provider]: Object.fromEntries(
            Object.entries(existing.config).map(([k, v]) => [k, v ?? ""])
          ),
        }
      : {}
  );
  const [overrides, setOverrides] = useState<Record<string, Record<string, CanonicalStatus>>>({});
  // Parte do sistema escolhida na tela; ausente, vale a salva ou a padrão da ferramenta
  const [moduleEdits, setModuleEdits] = useState<Record<string, ModuleChoice>>({});
  // Marcas de repetição digitadas na tela; ausentes, valem as salvas ou as padrão da ferramenta
  const [markEdits, setMarkEdits] = useState<Record<string, RepeatMarks>>({});
  const [previews, setPreviews] = useState<Record<string, ConnectorPreview>>({});

  const [busy, setBusy] = useState<"preview" | "save" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const connector = connectors.find((c) => c.provider === provider);
  if (!connector || !provider) {
    return <p className="text-xs text-rose-400">No connectors available.</p>;
  }

  const config = configs[provider] ?? {};
  const statusOverrides = overrides[provider] ?? {};
  const preview = previews[provider];
  const defaults = connector.default_mapping;
  const savedModule: ModuleChoice = {
    source: existing?.mapping.module_source ?? defaults.module_source,
    prefix: existing?.mapping.module_label_prefix ?? defaults.module_label_prefix,
  };
  const moduleChoice = moduleEdits[provider] ?? savedModule;
  const usesLabels = moduleChoice.source === "labels";
  const moduleChanged =
    moduleChoice.source !== savedModule.source || (usesLabels && moduleChoice.prefix.trim() !== savedModule.prefix);
  const savedLabels = existing?.mapping.recurring_labels ?? defaults.recurring_labels;
  const savedLinkTypes = existing?.mapping.duplicate_link_types ?? defaults.duplicate_link_types;
  const marks = markEdits[provider] ?? { labels: savedLabels.join(", "), linkTypes: savedLinkTypes.join(", ") };
  const markLabels = parseList(marks.labels);
  const markLinkTypes = parseList(marks.linkTypes);
  const marksChanged =
    !sameList(markLabels, savedLabels) ||
    (connector.supports_duplicate_links && !sameList(markLinkTypes, savedLinkTypes));
  const pendingChanges = Object.keys(statusOverrides).length + (moduleChanged ? 1 : 0) + (marksChanged ? 1 : 0);
  const required = new Set(connector.config_schema.required ?? []);
  const savedSecrets = new Set(existing?.saved_secrets ?? []);
  const teamStatuses = new Set(Object.keys(existing?.mapping.status_map ?? {}).map(normStatus));

  // Credencial vazia: na edição mantém a salva; numa conexão nova fica nula
  const configBody = () =>
    Object.fromEntries(
      Object.entries(connector.config_schema.properties).map(([field, schema]) => {
        const value = config[field]?.trim() ?? "";
        if (existing && schema.format === "password") return [field, value];
        return [field, value || null];
      })
    );

  // Só o que difere do padrão da ferramenta fica no mapping do time
  const moduleMapping = (): ConnectionMapping => {
    const result: ConnectionMapping = {};
    if (moduleChoice.source !== defaults.module_source) result.module_source = moduleChoice.source;
    const prefix = moduleChoice.prefix.trim();
    if (usesLabels && prefix !== defaults.module_label_prefix) result.module_label_prefix = prefix;
    return result;
  };

  const marksMapping = (): ConnectionMapping => {
    const result: ConnectionMapping = {};
    if (!sameList(markLabels, defaults.recurring_labels)) result.recurring_labels = markLabels;
    if (connector.supports_duplicate_links && !sameList(markLinkTypes, defaults.duplicate_link_types)) {
      result.duplicate_link_types = markLinkTypes;
    }
    return result;
  };

  const mappingBody = (): ConnectionMapping | undefined => {
    if (!pendingChanges) return undefined;
    // O mapping salvo é substituído: saem a parte do sistema e as marcas antigas e entram as escolhidas
    const saved = { ...(existing?.mapping ?? {}) };
    delete saved.module_source;
    delete saved.module_label_prefix;
    delete saved.recurring_labels;
    delete saved.duplicate_link_types;
    return {
      ...saved,
      ...moduleMapping(),
      ...marksMapping(),
      status_map: { ...(saved.status_map ?? {}), ...statusOverrides },
    };
  };

  const runPreview = async () => {
    setBusy("preview");
    setError(null);
    try {
      // No preview a escolha vai explícita: ela vale por cima do mapping salvo da conexão
      const moduleTryout = moduleChanged
        ? { module_source: moduleChoice.source, module_label_prefix: moduleChoice.prefix.trim() || defaults.module_label_prefix }
        : {};
      const marksTryout = marksChanged
        ? {
            recurring_labels: markLabels,
            ...(connector.supports_duplicate_links ? { duplicate_link_types: markLinkTypes } : {}),
          }
        : {};
      const tryout = pendingChanges ? { ...moduleTryout, ...marksTryout, status_map: statusOverrides } : undefined;
      const result = existing
        ? await previewConnection(existing.id, { config: configBody(), mapping: tryout })
        : await previewConnector(provider, { config: configBody(), mapping: tryout });
      setPreviews((prev) => ({ ...prev, [provider]: result }));
    } catch (err) {
      setError(errorMessage(err, "Preview failed."));
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    setBusy("save");
    setError(null);
    const finalName = name.trim() || connector.label;
    try {
      if (existing) {
        const updated = await updateConnection(existing.id, {
          name: finalName,
          config: configBody(),
          mapping: mappingBody(),
          sync_interval_minutes: syncInterval,
        });
        onDone({
          tone: "ok",
          message: updated.needs_full_sync
            ? `Saved "${finalName}". The next sync fetches every ticket again so the change applies to all of them; run "Sync now" to apply it right away.`
            : `Saved "${finalName}".`,
        });
        return;
      }

      const created = await createConnection({
        name: finalName,
        provider,
        config: configBody(),
        mapping: mappingBody(),
        sync_interval_minutes: syncInterval,
      });
      // Primeira importação em segundo plano; o painel acompanha e mostra o resultado quando terminar
      try {
        await syncConnection(created.id);
        onDone({
          tone: "ok",
          message: `Connected "${finalName}". The first sync is running; the result shows up here when it finishes.`,
        });
      } catch (err) {
        onDone({
          tone: "error",
          message: `Saved "${finalName}", but the first sync failed: ${errorMessage(err, "unknown error")}`,
        });
      }
    } catch (err) {
      setError(errorMessage(err, "Could not save the connection."));
      setBusy(null);
    }
  };

  const setOverride = (raw: string, status: CanonicalStatus) => {
    setOverrides((prev) => ({ ...prev, [provider]: { ...prev[provider], [raw]: status } }));
  };

  const setModuleChoice = (change: Partial<ModuleChoice>) => {
    setModuleEdits((prev) => ({ ...prev, [provider]: { ...moduleChoice, ...change } }));
  };

  const setMarks = (change: Partial<RepeatMarks>) => {
    setMarkEdits((prev) => ({ ...prev, [provider]: { ...marks, ...change } }));
  };

  const bugCount = preview?.types.Bug ?? 0;
  const nameId = `connection-name-${existing?.id ?? "new"}`;
  const intervalId = `connection-interval-${existing?.id ?? "new"}`;
  const moduleSourceId = `connection-${existing?.id ?? "new"}-${provider}-module-source`;
  const modulePrefixId = `connection-${existing?.id ?? "new"}-${provider}-module-prefix`;
  const repeatLabelsId = `connection-${existing?.id ?? "new"}-${provider}-repeat-labels`;
  const linkTypesId = `connection-${existing?.id ?? "new"}-${provider}-link-types`;
  // O Azure DevOps chama as labels de tags
  const labelWord = provider === "azure-devops" ? "tag" : "label";
  const moduleOptions = connector.module_sources.some((s) => s.value === moduleChoice.source)
    ? connector.module_sources
    : [...connector.module_sources, { value: moduleChoice.source, label: moduleChoice.source }];
  // Intervalo definido pela API fora das opções da tela continua selecionável
  const intervalOptions = SYNC_INTERVALS.some((i) => i.minutes === syncInterval)
    ? SYNC_INTERVALS
    : [...SYNC_INTERVALS, { minutes: syncInterval, label: intervalLabel(syncInterval) }];

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        save();
      }}
      aria-label={existing ? `Edit ${existing.name}` : "New connection"}
      className="p-4 rounded-xl bg-slate-950 border border-slate-800 space-y-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-white">
          {existing ? `Edit ${existing.name}` : "Connect a tool"}
        </h3>
        {existing ? (
          <span className="text-[11px] text-slate-400">{connector.label}</span>
        ) : (
          <div className="flex flex-wrap items-center gap-2" role="tablist" aria-label="Tool">
            {connectors.map((c) => (
              <button
                type="button"
                role="tab"
                key={c.provider}
                aria-selected={provider === c.provider}
                onClick={() => {
                  setProvider(c.provider);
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
        )}
      </div>

      {existing && !existing.credentials_ok && (
        <p className="flex items-start gap-2 text-xs text-amber-300">
          <KeyRound className="w-3.5 h-3.5 mt-0.5 shrink-0" />
          The saved credentials can&apos;t be read any more (the server&apos;s encryption key changed). Enter them
          again to keep syncing.
        </p>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        <div className="space-y-1">
          <label htmlFor={nameId} className="block text-[11px] font-medium text-slate-400">
            Connection name
          </label>
          <input
            id={nameId}
            maxLength={200}
            placeholder={`e.g. ${connector.label} - Checkout team`}
            value={name}
            onChange={(e) => setName(e.target.value)}
            className={INPUT_CLASS}
          />
        </div>
        <div className="space-y-1">
          <label htmlFor={intervalId} className="block text-[11px] font-medium text-slate-400">
            Automatic sync
          </label>
          <select
            id={intervalId}
            value={syncInterval}
            onChange={(e) => setSyncInterval(Number(e.target.value))}
            className={INPUT_CLASS}
          >
            {intervalOptions.map((option) => (
              <option key={option.minutes} value={option.minutes}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        {Object.entries(connector.config_schema.properties).map(([field, schema]) => {
          const id = `connection-${existing?.id ?? "new"}-${provider}-${field}`;
          const keepsSaved = schema.format === "password" && savedSecrets.has(field);
          const isRequired = required.has(field) && !keepsSaved;
          return (
            <div key={field} className="space-y-1">
              <label htmlFor={id} className="block text-[11px] font-medium text-slate-400">
                {schema.title ?? field}
                {isRequired && <span className="text-rose-400"> *</span>}
              </label>
              <input
                id={id}
                required={isRequired}
                type={inputType(schema)}
                autoComplete={schema.format === "password" ? "off" : undefined}
                placeholder={keepsSaved ? "Saved - leave blank to keep" : schema.placeholder}
                value={config[field] ?? ""}
                onChange={(e) =>
                  setConfigs((prev) => ({ ...prev, [provider]: { ...prev[provider], [field]: e.target.value } }))
                }
                className={INPUT_CLASS}
              />
            </div>
          );
        })}
        <div className="space-y-1">
          <label htmlFor={moduleSourceId} className="block text-[11px] font-medium text-slate-400">
            Part of the system from
          </label>
          <select
            id={moduleSourceId}
            value={moduleChoice.source}
            onChange={(e) => setModuleChoice({ source: e.target.value })}
            className={INPUT_CLASS}
          >
            {moduleOptions.map((option) => (
              <option key={option.value} value={option.value}>
                {option.value === defaults.module_source ? `${option.label} (default)` : option.label}
              </option>
            ))}
          </select>
          <p className="text-[11px] text-slate-500">Tickets without it go to &quot;{defaults.default_module}&quot;.</p>
        </div>
        {usesLabels && (
          <div className="space-y-1">
            <label htmlFor={modulePrefixId} className="block text-[11px] font-medium text-slate-400">
              Label prefix<span className="text-rose-400"> *</span>
            </label>
            <input
              id={modulePrefixId}
              required
              maxLength={50}
              placeholder={defaults.module_label_prefix}
              value={moduleChoice.prefix}
              onChange={(e) => setModuleChoice({ prefix: e.target.value })}
              className={INPUT_CLASS}
            />
            <p className="text-[11px] text-slate-500">
              e.g. &quot;{moduleChoice.prefix.trim() || defaults.module_label_prefix}Checkout&quot; puts the ticket in
              Checkout.
            </p>
          </div>
        )}
        <div className="space-y-1">
          <label htmlFor={repeatLabelsId} className="block text-[11px] font-medium text-slate-400">
            Repeat {labelWord}s
          </label>
          <input
            id={repeatLabelsId}
            maxLength={200}
            placeholder={defaults.recurring_labels.join(", ")}
            value={marks.labels}
            onChange={(e) => setMarks({ labels: e.target.value })}
            className={INPUT_CLASS}
          />
          <p className="text-[11px] text-slate-500">
            {markLabels.length
              ? `A ticket with one of these ${labelWord}s counts as a repeat of an earlier problem. Separate them with commas.`
              : `No ${labelWord} marks a repeat: only reopened tickets${
                  connector.supports_duplicate_links ? " and duplicate links" : ""
                } count as recurring.`}
          </p>
        </div>
        {connector.supports_duplicate_links && (
          <div className="space-y-1">
            <label htmlFor={linkTypesId} className="block text-[11px] font-medium text-slate-400">
              Duplicate link types
            </label>
            <input
              id={linkTypesId}
              maxLength={200}
              placeholder={defaults.duplicate_link_types.join(", ")}
              value={marks.linkTypes}
              onChange={(e) => setMarks({ linkTypes: e.target.value })}
              className={INPUT_CLASS}
            />
            <p className="text-[11px] text-slate-500">
              A link of one of these types marks the newer ticket as a repeat of the older one. Separate them with
              commas.
            </p>
          </div>
        )}
      </div>

      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <p className="text-[11px] text-slate-500">
          Credentials are encrypted on the server and never shown again. Preview the mapping before saving.
        </p>
        <div className="flex items-center gap-2 self-end sm:self-auto">
          <button
            type="button"
            onClick={onCancel}
            disabled={busy === "save"}
            className="px-3 py-2 rounded-lg text-xs font-medium text-slate-400 hover:text-slate-200 transition-colors disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={busy !== null}
            onClick={(e) => {
              // Mesma validação nativa do formulário antes de chamar a ferramenta
              if (e.currentTarget.form?.reportValidity()) runPreview();
            }}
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
            type="submit"
            disabled={busy !== null}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white transition-colors disabled:opacity-50"
          >
            {busy === "save" && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            {existing ? (busy === "save" ? "Saving..." : "Save changes") : busy === "save" ? "Saving..." : "Save and sync"}
          </button>
        </div>
      </div>

      <div aria-live="polite" className="text-xs">
        {error && <p className="text-rose-400 font-medium">{error}</p>}
      </div>

      {preview && (
        <section aria-label="Mapping preview" className="space-y-3 pt-3 border-t border-slate-800">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-semibold text-white">{preview.fetched} tickets found</span>
            <span className="text-slate-600">·</span>
            <span className={bugCount ? "text-slate-300" : "text-amber-400"}>{bugCount} counted as bugs</span>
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

          <div className="space-y-1.5">
            <p className="text-[11px] font-semibold uppercase text-slate-400">Part of the system</p>
            <ul aria-label="Part of the system" className="flex flex-wrap gap-1.5">
              {Object.entries(preview.modules).map(([moduleName, count]) => (
                <li
                  key={moduleName}
                  className={`px-2 py-0.5 rounded border text-[11px] ${
                    moduleName === preview.default_module
                      ? "border-amber-500/30 bg-amber-500/10 text-amber-300"
                      : "border-slate-700 bg-slate-900 text-slate-300"
                  }`}
                >
                  {moduleName} <span className="font-mono text-slate-500">{count}</span>
                </li>
              ))}
            </ul>
            {preview.without_module > 0 && (
              <p className="text-[11px] text-slate-500">
                {preview.without_module} of {preview.fetched} tickets have no part of the system in {connector.label}{" "}
                and go to &quot;{preview.default_module}&quot;.
              </p>
            )}
          </div>

          <div className="space-y-1.5">
            <p className="text-[11px] font-semibold uppercase text-slate-400">Repeats</p>
            <p className="text-xs text-slate-300">
              {preview.with_recurring_label} with a repeat {labelWord}
              {connector.supports_duplicate_links && ` · ${preview.with_duplicate_link} with a duplicate link`}
            </p>
            {preview.with_recurring_label + preview.with_duplicate_link === 0 && (
              <p className="text-[11px] text-slate-500">
                None of these tickets is marked as a repeat yet. Reopened tickets still count as recurring.
              </p>
            )}
          </div>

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
                  const teamMapped = !statusOverrides[row.raw] && teamStatuses.has(normStatus(row.raw));
                  return (
                    <tr key={row.raw} className={unmapped ? "bg-amber-500/5" : undefined}>
                      <td className="py-2 pr-4 text-slate-200">
                        {row.raw}
                        {unmapped && <span className="ml-2 text-[11px] text-amber-400">not mapped</span>}
                        {teamMapped && <span className="ml-2 text-[11px] text-indigo-300">team mapping</span>}
                        {statusOverrides[row.raw] && (
                          <span className="ml-2 text-[11px] text-indigo-300">changed</span>
                        )}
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
                          {row.mapped === "Mixed" && !statusOverrides[row.raw] && <option value="">Mixed</option>}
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
              Mapping changes are saved with the connection and used by every sync.
            </p>
          )}
        </section>
      )}
    </form>
  );
}
