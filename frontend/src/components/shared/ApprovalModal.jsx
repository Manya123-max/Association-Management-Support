import React from 'react';

export function ApprovalModal({ isOpen, onClose, onApprove, ticket }) {
  if (!isOpen || !ticket) return null;

  const action = ticket.proposedAction || {
    tool: ticket.agentAssigned ? `${ticket.agentAssigned} Execution` : "Salesforce Operations & Access Mutation",
    diff: `Target System: Salesforce CRM (4CECloud Labs)\nTicket Key: ${ticket.id}\nAction: Execute staged resolution for "${ticket.title || ticket.id}"\nGovernance Tier: Tier 2 (Human Authorization Required)`,
    safetyScore: "99.2%",
    impact: "Audited Salesforce CRM Mutation with Mandatory Readback Check"
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-xs">
      <div className="w-full max-w-xl bg-white rounded-lg shadow-2xl border border-slate-200 overflow-hidden animate-in fade-in duration-200">
        {/* Header */}
        <div className="bg-amber-500 text-white px-5 py-3 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span className="material-symbols-outlined text-lg">warning</span>
            <span className="font-jetbrainsMono text-xs font-bold uppercase tracking-wider">Human Authorization Required</span>
          </div>
          <button onClick={onClose} className="text-amber-100 hover:text-white transition-colors">
            <span className="material-symbols-outlined text-lg">close</span>
          </button>
        </div>

        {/* Content */}
        <div className="p-6 space-y-4">
          <div>
            <span className="font-jetbrainsMono text-[10px] text-slate-500 uppercase tracking-wider">Target Incident</span>
            <h3 className="font-geist text-base font-semibold text-slate-900">{ticket.id}: {ticket.title}</h3>
          </div>

          <div className="bg-slate-50 p-3 rounded border border-slate-200 space-y-2">
            <div className="flex items-center justify-between font-jetbrainsMono text-xs">
              <span className="text-slate-500">Staged Tool Invocation:</span>
              <span className="font-semibold text-indigo-600">{action.tool}</span>
            </div>
            <div className="flex items-center justify-between font-jetbrainsMono text-xs">
              <span className="text-slate-500">AI Safety Score:</span>
              <span className="font-bold text-emerald-600">{action.safetyScore}</span>
            </div>
            <div className="flex items-center justify-between font-jetbrainsMono text-xs">
              <span className="text-slate-500">Expected Impact:</span>
              <span className="text-slate-800">{action.impact}</span>
            </div>
          </div>

          {/* Diff Box */}
          <div>
            <span className="font-jetbrainsMono text-[11px] font-semibold text-slate-700 block mb-1">Payload Diff:</span>
            <pre className="bg-slate-900 text-slate-100 p-3 rounded font-jetbrainsMono text-xs overflow-x-auto leading-relaxed">
              <code>{action.diff}</code>
            </pre>
          </div>
        </div>

        {/* Footer Actions */}
        <div className="bg-slate-50 px-6 py-4 border-t border-slate-200 flex items-center justify-between">
          <button
            onClick={onClose}
            className="px-4 py-2 rounded text-xs font-jetbrainsMono font-medium text-slate-700 bg-white border border-slate-300 hover:bg-slate-100 transition-colors"
          >
            Deny & Terminate Agent
          </button>
          <button
            onClick={() => {
              onApprove(ticket.id, action);
              onClose();
            }}
            className="px-5 py-2 rounded text-xs font-jetbrainsMono font-bold text-white bg-slate-900 hover:bg-slate-800 transition-colors shadow-sm"
          >
            Authorize & Execute Action
          </button>
        </div>
      </div>
    </div>
  );
}
