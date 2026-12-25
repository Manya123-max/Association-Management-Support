import React from 'react';
import { ShieldCheck, Copy, AlertCircle } from 'lucide-react';

export function GitHubAppStatusCard({ statusInfo, onCopySetupUrl }) {
  const setupUrl = statusInfo?.setup_url || `${window.location.origin}/integrations`;

  return (
    <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-bold text-slate-800 flex items-center gap-2">
          <ShieldCheck className="w-4 h-4 text-purple-600" />
          GitHub App Status
        </h2>
        <span className={`px-2 py-0.5 rounded-full text-[11px] font-bold ${
          statusInfo?.configured ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'
        }`}>
          {statusInfo?.configured ? 'Configured & Active' : 'Setup Required'}
        </span>
      </div>

      <div className="space-y-2 text-xs">
        <div className="flex justify-between py-1.5 border-b border-slate-100">
          <span className="text-slate-500">App Slug:</span>
          <span className="font-mono font-medium text-slate-700">{statusInfo?.app_slug || 'ams-code-engineering'}</span>
        </div>
        <div className="flex justify-between py-1.5 border-b border-slate-100">
          <span className="text-slate-500">App ID Configured:</span>
          <span className="font-semibold text-slate-700">{statusInfo?.app_id_configured ? 'Yes' : 'No'}</span>
        </div>
        <div className="flex justify-between py-1.5 border-b border-slate-100">
          <span className="text-slate-500">Private Key:</span>
          <span className="font-semibold text-slate-700">{statusInfo?.private_key_configured ? 'Loaded (PEM)' : 'Missing'}</span>
        </div>
        <div className="flex justify-between py-1.5 border-b border-slate-100">
          <span className="text-slate-500">Webhook Secret:</span>
          <span className="font-semibold text-slate-700">{statusInfo?.webhook_secret_configured ? 'Configured' : 'Missing'}</span>
        </div>
        <div className="flex justify-between py-1.5 items-center">
          <span className="text-slate-500">Setup URL:</span>
          <div className="flex items-center gap-1.5">
            <code className="font-mono font-medium text-slate-700 text-[11px] bg-slate-100 px-1.5 py-0.5 rounded">
              {setupUrl}
            </code>
            <button
              type="button"
              onClick={() => onCopySetupUrl(setupUrl)}
              className="p-1 text-slate-400 hover:text-purple-600 rounded transition"
              title="Copy Setup URL for GitHub App settings"
            >
              <Copy className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>

      <div className="p-2.5 bg-purple-50/70 rounded-lg border border-purple-100 text-[11px] text-purple-900 leading-relaxed">
        <strong>Auto-Redirect Note:</strong> For GitHub to automatically redirect back to ResolveNow after you click Install on GitHub, ensure <strong>Setup URL</strong> in your GitHub App settings is set to <code className="bg-white px-1 py-0.5 rounded border border-purple-200 font-mono text-[10px]">{setupUrl}</code> and <strong>Redirect on update</strong> is enabled.
      </div>

      {statusInfo?.setup_instructions && (
        <div className="p-3 bg-amber-50 rounded-lg border border-amber-200 text-amber-900 text-xs flex gap-2">
          <AlertCircle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
          <span>{statusInfo.setup_instructions}</span>
        </div>
      )}
    </div>
  );
}
