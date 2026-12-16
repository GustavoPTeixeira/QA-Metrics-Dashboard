"use client";

import { useState } from "react";
import { Check, Copy, Loader2 } from "lucide-react";
import { SavedConnection } from "@/types/api";
import { disableWebhook, enableWebhook, webhookUrl } from "@/lib/api";
import { timeAgo } from "@/lib/sync";

interface ConnectionWebhookProps {
  connection: SavedConnection;
  onChange: (connection: SavedConnection) => void;
}

function CopyField({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="space-y-1">
      <span className="block text-[11px] font-medium text-slate-400">{label}</span>
      <div className="flex items-center gap-2">
        <code className="flex-1 min-w-0 truncate px-3 py-2 rounded-lg bg-slate-900 border border-slate-800 text-xs text-slate-200">
          {value}
        </code>
        <button
          type="button"
          onClick={() =>
            navigator.clipboard.writeText(value).then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            })
          }
          aria-label={`Copy ${label.toLowerCase()}`}
          className="p-2 rounded-lg text-slate-400 hover:text-slate-100 hover:bg-slate-800"
        >
          {copied ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
        </button>
      </div>
    </div>
  );
}

export function ConnectionWebhook({ connection, onChange }: ConnectionWebhookProps) {
  const { webhook } = connection;
  // O segredo só existe nesta tela, logo depois de gerado
  const [secret, setSecret] = useState<string | null>(null);
  const [confirmRotate, setConfirmRotate] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!webhook.supported) {
    return (
      <p className="text-[11px] text-slate-400">
        {connection.provider_label} doesn&apos;t send webhooks here yet. Use Sync now to bring in changes.
      </p>
    );
  }

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed.");
    } finally {
      setBusy(false);
    }
  };

  const generate = () =>
    run(async () => {
      const result = await enableWebhook(connection.id);
      setSecret(result.secret);
      setConfirmRotate(false);
      onChange(result.connection);
    });

  const turnOff = () =>
    run(async () => {
      onChange(await disableWebhook(connection.id));
      setSecret(null);
    });

  return (
    <div className="space-y-3">
      <p className="text-[11px] text-slate-400">
        With a webhook, {connection.provider_label} sends each ticket change as it happens, mapped with this
        connection&apos;s mapping.{" "}
        {webhook.enabled
          ? webhook.last_received_at
            ? `Last call received ${timeAgo(webhook.last_received_at)}.`
            : "No call received yet."
          : "Webhook is off."}
      </p>

      {webhook.enabled && <CopyField label="Webhook URL" value={webhookUrl(webhook.path)} />}

      {secret && (
        <div className="space-y-2 p-3 rounded-lg border border-amber-500/30 bg-amber-500/5">
          <CopyField label="Secret" value={secret} />
          <p className="text-[11px] text-amber-300">Copy it now: it won&apos;t be shown again.</p>
          <p className="text-[11px] text-slate-300">{webhook.setup}</p>
          <p className="text-[11px] text-slate-500">
            {connection.provider_label} must be able to reach this URL. An address like localhost only works for a
            tool running on this machine.
          </p>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 text-xs">
        {!webhook.enabled ? (
          <button
            type="button"
            onClick={generate}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-semibold bg-indigo-600 hover:bg-indigo-500 text-white disabled:opacity-50"
          >
            {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            Turn on webhook
          </button>
        ) : confirmRotate ? (
          <>
            <span className="text-slate-300">
              {connection.provider_label} calls will be refused until you paste the new secret there.
            </span>
            <button
              type="button"
              onClick={generate}
              disabled={busy}
              className="px-3 py-1.5 rounded-lg font-semibold bg-amber-600 hover:bg-amber-500 text-white disabled:opacity-50"
            >
              Generate new secret
            </button>
            <button
              type="button"
              onClick={() => setConfirmRotate(false)}
              className="px-3 py-1.5 rounded-lg text-slate-400 hover:text-slate-200"
            >
              Cancel
            </button>
          </>
        ) : (
          <>
            <button
              type="button"
              onClick={() => setConfirmRotate(true)}
              disabled={busy}
              className="px-3 py-1.5 rounded-lg font-semibold border border-slate-700 bg-slate-800 hover:bg-slate-700 text-slate-100 disabled:opacity-50"
            >
              New secret
            </button>
            <button
              type="button"
              onClick={turnOff}
              disabled={busy}
              className="px-3 py-1.5 rounded-lg text-slate-400 hover:text-rose-300 disabled:opacity-50"
            >
              Turn off
            </button>
          </>
        )}
      </div>

      <div aria-live="polite" className="text-xs">
        {error && <p className="text-rose-400 font-medium">{error}</p>}
      </div>
    </div>
  );
}
