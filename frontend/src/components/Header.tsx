"use client";

import { Activity, RefreshCw, ShieldCheck } from "lucide-react";

interface HeaderProps {
  apiHealthy: boolean | null;
  isLoading: boolean;
  onRefresh: () => void;
}

// O período agora fica na linha de filtros da página; aqui ficam só o estado da API e o Refresh
export function Header({ apiHealthy, isLoading, onRefresh }: HeaderProps) {
  return (
    <header className="border-b border-slate-800 bg-slate-900/80 backdrop-blur-md sticky top-0 z-20">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="p-2.5 rounded-xl bg-indigo-500/10 border border-indigo-500/20 text-indigo-400">
            <ShieldCheck className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-xl font-bold tracking-tight text-white">QA Metrics Dashboard</h1>
            <p className="text-xs text-slate-400 mt-0.5">New and recurring bugs from every tool</p>
          </div>
        </div>

        <div className="flex items-center gap-3 self-start sm:self-auto">
          <div
            className={`flex items-center gap-2 px-3 py-1.5 rounded-full text-xs font-medium border ${
              apiHealthy === null
                ? "bg-slate-800/50 text-slate-400 border-slate-700"
                : apiHealthy
                ? "bg-emerald-500/10 text-emerald-400 border-emerald-500/20"
                : "bg-rose-500/10 text-rose-400 border-rose-500/20"
            }`}
          >
            <Activity className="w-3.5 h-3.5" />
            <span>
              {apiHealthy === null ? "Checking API..." : apiHealthy ? "API Online" : "API Offline"}
            </span>
          </div>
          <button
            onClick={onRefresh}
            disabled={isLoading}
            title="Refresh"
            aria-label="Refresh"
            className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition-colors disabled:opacity-50"
          >
            <RefreshCw className={`w-4 h-4 ${isLoading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>
    </header>
  );
}
