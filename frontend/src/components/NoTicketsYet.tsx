import { Cable, Inbox } from "lucide-react";

interface NoTicketsYetProps {
  onOpenConnections: () => void;
}

// Tela vazia: nenhuma ferramenta trouxe tickets ainda, então não há números para mostrar
export function NoTicketsYet({ onOpenConnections }: NoTicketsYetProps) {
  return (
    <section
      aria-labelledby="no-tickets-title"
      className="rounded-xl bg-slate-900/90 border border-slate-800 px-6 py-12 flex flex-col items-center text-center gap-3"
    >
      <div className="p-3 rounded-xl bg-indigo-500/10 border border-indigo-500/20 text-indigo-400">
        <Inbox aria-hidden="true" className="w-6 h-6" />
      </div>
      <h2 id="no-tickets-title" className="text-base font-semibold text-white">
        No tickets yet
      </h2>
      <p className="max-w-md text-sm text-slate-400">
        Connect Jira, Azure DevOps, GitHub or Trello and run a sync. New and recurring bugs will
        show up here.
      </p>
      <button
        type="button"
        onClick={onOpenConnections}
        className="mt-2 inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-xs font-medium bg-indigo-600 hover:bg-indigo-500 text-white transition-colors"
      >
        <Cable aria-hidden="true" className="w-4 h-4" />
        Open Connections
      </button>
    </section>
  );
}
