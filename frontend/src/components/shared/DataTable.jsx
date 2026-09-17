import React from 'react';
import { StatusBadge } from './StatusBadge';
import { useNavigate } from 'react-router-dom';

export function DataTable({ tickets, onOpenApproval }) {
  const navigate = useNavigate();

  return (
    <div className="bg-surface-container-lowest rounded border border-outline-variant/30 shadow-sm overflow-hidden">
      <div className="overflow-x-auto">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="bg-surface-container-low border-b border-outline-variant/30 font-label-xs text-label-xs text-on-surface-variant uppercase tracking-wider h-8">
              <th className="px-space-md py-space-xs font-semibold">Severity</th>
              <th className="px-space-md py-space-xs font-semibold">Incident ID</th>
              <th className="px-space-md py-space-xs font-semibold">Title / Summary</th>
              <th className="px-space-md py-space-xs font-semibold">Customer</th>
              <th className="px-space-md py-space-xs font-semibold">Assigned Agent</th>
              <th className="px-space-md py-space-xs font-semibold">Status</th>
              <th className="px-space-md py-space-xs font-semibold">SLA</th>
              <th className="px-space-md py-space-xs text-right font-semibold">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-outline-variant/15 font-body-md text-body-md text-on-surface">
            {tickets.map((t) => (
              <tr
                key={t.id}
                className="hover:bg-surface-container-low/70 transition-colors group cursor-pointer h-11"
                onClick={() => navigate(`/tickets/${t.id}`)}
              >
                <td className="px-space-md py-space-sm whitespace-nowrap">
                  <StatusBadge severity={t.severity} />
                </td>
                <td className="px-space-md py-space-sm font-label-md text-label-md font-bold text-on-surface whitespace-nowrap">
                  {t.id}
                </td>
                <td className="px-space-md py-space-sm max-w-md">
                  <div className="font-title-md text-title-md text-on-surface truncate">{t.title}</div>
                  <div className="font-body-sm text-body-sm text-on-surface-variant truncate">{t.summary}</div>
                </td>
                <td className="px-space-md py-space-sm text-on-surface font-medium whitespace-nowrap">
                  {t.customer}
                </td>
                <td className="px-space-md py-space-sm font-label-sm text-label-sm text-secondary font-semibold whitespace-nowrap">
                  {t.agentAssigned}
                </td>
                <td className="px-space-md py-space-sm whitespace-nowrap">
                  <StatusBadge status={t.status} />
                </td>
                <td className="px-space-md py-space-sm font-label-xs text-label-xs text-on-surface-variant whitespace-nowrap">
                  {t.slaRemaining}
                </td>
                <td className="px-space-md py-space-sm text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                  {t.humanApprovalRequired ? (
                    <button
                      onClick={() => onOpenApproval(t)}
                      className="px-space-sm py-1 rounded bg-error text-on-error font-label-xs text-label-xs font-bold hover:bg-error/90 transition-colors shadow-xs animate-pulse"
                    >
                      Approve Action
                    </button>
                  ) : (
                    <button
                      onClick={() => navigate(`/tickets/${t.id}`)}
                      className="px-space-sm py-1 rounded bg-surface-container-high text-on-surface font-label-xs text-label-xs font-medium hover:bg-surface-container transition-colors"
                    >
                      Inspect Trace
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
