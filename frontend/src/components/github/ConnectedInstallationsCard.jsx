import React from 'react';
import { Radio, Plus, ArrowRight, RefreshCw } from 'lucide-react';

export function ConnectedInstallationsCard({
  installations,
  syncing,
  GitHubIcon,
  onOpenConnectModal,
  onViewRepositories,
  onSyncInstallation,
  onRequestDisconnect,
}) {
  return (
    <div className="lg:col-span-2 bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-bold text-slate-800 flex items-center gap-2">
          <Radio className="w-4 h-4 text-purple-600" />
          Connected GitHub Installations ({installations.length})
        </h2>

        <button
          onClick={onOpenConnectModal}
          className="px-2.5 py-1 text-xs font-semibold text-purple-700 bg-purple-50 hover:bg-purple-100 rounded-lg border border-purple-200 transition flex items-center gap-1"
        >
          <Plus className="w-3.5 h-3.5" />
          Connect Installed App
        </button>
      </div>

      {installations.length === 0 ? (
        <div className="text-center py-8 px-4 bg-slate-50 rounded-lg border border-dashed border-slate-200">
          <GitHubIcon className="w-8 h-8 text-slate-300 mx-auto mb-2" />
          <p className="text-xs font-semibold text-slate-700">No GitHub installations registered yet.</p>
          <p className="text-[11px] text-slate-500 mt-1 max-w-sm mx-auto">
            If you already installed the GitHub App on your personal or organization account:
          </p>
          <button
            onClick={onOpenConnectModal}
            className="mt-3 px-3.5 py-1.5 text-xs font-semibold text-white bg-purple-600 hover:bg-purple-700 rounded-lg shadow-xs transition inline-flex items-center gap-1.5"
          >
            <Radio className="w-3.5 h-3.5" />
            Connect Installed App (1-Click)
          </button>
        </div>
      ) : (
        <div className="space-y-3">
          {installations.map((inst) => (
            <div
              key={inst.id}
              className="flex flex-col sm:flex-row sm:items-center justify-between p-3.5 bg-slate-50/70 border border-slate-200/80 rounded-xl gap-3"
            >
              <div className="flex items-center gap-3">
                <div className="w-9 h-9 rounded-lg bg-slate-900 text-white flex items-center justify-center font-bold text-sm">
                  {inst.account_login?.charAt(0).toUpperCase()}
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-bold text-slate-900">{inst.account_login}</span>
                    <span className="px-1.5 py-0.5 bg-slate-200 text-slate-700 text-[10px] font-semibold rounded">
                      {inst.account_type}
                    </span>
                    <span className="px-1.5 py-0.5 bg-emerald-100 text-emerald-800 text-[10px] font-bold rounded">
                      Active
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-500 flex items-center gap-3 mt-0.5">
                    <span>Installation ID: <code className="font-mono">{inst.installation_id}</code></span>
                    <span>•</span>
                    <span>{inst.repositories_count || 0} repositories synchronized</span>
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-2 self-end sm:self-auto">
                <button
                  onClick={() => onViewRepositories(inst.account_login)}
                  className="px-2.5 py-1.5 text-xs font-semibold text-slate-700 bg-white hover:bg-slate-100 border border-slate-200 rounded-lg shadow-2xs transition flex items-center gap-1"
                  title="Scroll to repositories in registry"
                >
                  <span>View Repos</span>
                  <ArrowRight className="w-3 h-3 text-purple-600" />
                </button>
                <button
                  onClick={() => onSyncInstallation(inst.installation_id)}
                  disabled={syncing}
                  className="px-3 py-1.5 text-xs font-semibold text-purple-700 bg-purple-50 hover:bg-purple-100 rounded-lg border border-purple-200 transition flex items-center gap-1.5"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} />
                  Sync Repos
                </button>
                <button
                  onClick={() => onRequestDisconnect(inst)}
                  className="px-2.5 py-1.5 text-xs font-semibold text-rose-600 hover:bg-rose-50 rounded-lg border border-rose-200 transition"
                  title="Disconnect Installation"
                >
                  Disconnect
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
