import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useTickets } from '../hooks/useTickets';
import { apiService } from '../services/apiService';

export function TicketsQueuePage() {
  const navigate = useNavigate();
  const { tickets, refreshTickets } = useTickets();
  const [resolvingTicketId, setResolvingTicketId] = useState(null);

  const latestTicket = tickets && tickets.length > 0 ? tickets[0] : null;

  const handleResolveWithAgent = async (e, ticketId) => {
    e.stopPropagation();
    setResolvingTicketId(ticketId);
    await apiService.resolveTicketViaAgent(ticketId);
    setResolvingTicketId(null);
    if (refreshTickets) refreshTickets();
  };

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200">
      {/* Stream Ticker Bar */}
      <div className="flex items-center justify-between bg-surface-container-lowest px-5 py-3 rounded-xl border border-outline-variant/20 shadow-xs">
        <div className="flex items-center gap-3 min-w-0">
          <span className="relative flex h-2.5 w-2.5 shrink-0">
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-secondary opacity-75"></span>
            <span className="relative inline-flex rounded-full h-2.5 w-2.5 bg-secondary"></span>
          </span>
          <span className="text-xs uppercase font-extrabold tracking-wider text-secondary">Live Stream</span>
          <span className="text-outline-variant text-xs">/</span>
          <span className="font-mono text-xs text-on-surface font-bold truncate">
            {latestTicket ? latestTicket.id : 'KAN-5'}
          </span>
          <span className="text-xs text-on-surface-variant truncate font-normal">
            {latestTicket ? `${latestTicket.title} • AI Agent Active` : 'Fetching tickets...'}
          </span>
        </div>
        <div className="flex items-center gap-4 shrink-0">
          <div className="flex items-center gap-1.5 text-xs text-on-surface-variant font-semibold">
            <span className="material-symbols-outlined text-sm text-secondary">bolt</span>
            <span>Live Project Sync</span>
          </div>
        </div>
      </div>

      {/* Operational Header & Counter Chips */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs">
        <div className="flex flex-col space-y-1 min-w-0">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl lg:text-3xl font-bold text-on-surface tracking-tight">Real-Time Ticket Queue</h1>
          </div>
          <p className="text-sm font-normal text-on-surface-variant">
            Incident queue ingested and processed by Autonomous AI Agents.
          </p>
        </div>

        {/* Quick Metrics */}
        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <div className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-surface-container border border-outline-variant/20 text-on-surface">
            <span className="text-xs font-semibold text-on-surface-variant">Total Issues</span>
            <span className="font-mono text-xs font-bold">{tickets ? tickets.length : 0}</span>
          </div>
          <div className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-secondary-fixed text-on-secondary-fixed">
            <span className="material-symbols-outlined text-sm text-secondary">check_circle</span>
            <span className="text-xs font-bold">Resolved in Salesforce</span>
            <span className="font-mono text-xs font-extrabold">
              {tickets ? tickets.filter(t => t.isResolvedByClaude || t.status === 'Resolved').length : 0}
            </span>
          </div>
        </div>
      </div>

      {/* High-Density Incident Queue Table */}
      <div className="bg-surface-container-lowest border border-outline-variant/20 rounded-xl shadow-xs overflow-hidden flex flex-col">
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left">
            <thead>
              <tr className="bg-surface-container-low/70 text-on-surface-variant text-xs font-bold uppercase tracking-wider border-b border-outline-variant/20">
                <th className="py-3.5 px-4 font-bold">Jira Key</th>
                <th className="py-3.5 px-4 font-bold">Reporter / Assignee</th>
                <th className="py-3.5 px-4 font-bold min-w-[280px]">Ticket Title & Requirement</th>
                <th className="py-3.5 px-4 font-bold">Priority</th>
                <th className="py-3.5 px-4 font-bold">Salesforce Status</th>
                <th className="py-3.5 px-4 text-right font-bold">AI Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-outline-variant/15 text-sm text-on-surface">
              {tickets && tickets.length > 0 ? (
                tickets.map((t) => {
                  const priorityName = t.severity || (t.operationalPriority === 'P1' ? 'High' : 'Medium');
                  const isP1 = t.operationalPriority === 'P1' || priorityName === 'High' || priorityName === 'Critical';

                  let priorityBadgeClass = "bg-blue-100 text-blue-800 border-blue-300";
                  let dotClass = "bg-blue-600";

                  if (priorityName === 'Critical') {
                    priorityBadgeClass = "bg-rose-100 text-rose-800 border-rose-300";
                    dotClass = "bg-rose-600";
                  } else if (priorityName === 'High') {
                    priorityBadgeClass = "bg-red-100 text-red-800 border-red-300";
                    dotClass = "bg-red-600";
                  } else if (priorityName === 'Medium') {
                    priorityBadgeClass = "bg-blue-100 text-blue-800 border-blue-300";
                    dotClass = "bg-blue-600";
                  } else if (priorityName === 'Low') {
                    priorityBadgeClass = "bg-slate-100 text-slate-800 border-slate-300";
                    dotClass = "bg-slate-500";
                  }

                  return (
                    <tr 
                      key={t.id} 
                      className={`hover:bg-surface-container-low/60 transition-colors group cursor-pointer ${
                        isP1 ? 'border-l-4 border-l-red-500 bg-red-50/10' : 'border-l-4 border-l-blue-500 bg-blue-50/10'
                      }`} 
                      onClick={() => navigate(`/tickets/${t.id}`)}
                    >
                      <td className="py-3.5 px-4 whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span className="material-symbols-outlined text-sm text-secondary">confirmation_number</span>
                          <span className="font-bold text-xs font-mono text-secondary hover:underline">{t.id}</span>
                        </div>
                      </td>
                      <td className="py-3.5 px-4 whitespace-nowrap">
                        <div className="flex flex-col gap-0.5">
                          <span className="font-semibold text-sm text-on-surface leading-tight">{t.reporter || t.customer || 'Jira User'}</span>
                          <span className="text-xs text-on-surface-variant font-medium">Assignee: <strong className="text-on-surface font-semibold">{t.agentAssigned || t.assignee || 'AI Reasoner'}</strong></span>
                        </div>
                      </td>
                      <td className="py-3.5 px-4">
                        <div className="flex flex-col gap-1">
                          <span className="font-semibold text-sm truncate max-w-md text-on-surface" title={t.title}>{t.title}</span>
                          <div className="flex items-center gap-2">
                            <span className="text-xs text-on-surface-variant truncate max-w-sm">{t.summary}</span>
                            <span className="px-1.5 py-0.2 rounded text-[10px] font-mono font-semibold bg-surface-container-high text-on-surface-variant shrink-0">
                              Effort: {t.effortLevel || 'Low'} | Risk: {t.securityRisk || 'Secure'}
                            </span>
                          </div>
                        </div>
                      </td>
                      <td className="py-3.5 px-4 whitespace-nowrap">
                        <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-extrabold shadow-2xs border ${priorityBadgeClass}`}>
                          <span className={`h-2 w-2 rounded-full ${dotClass}`}></span>
                          <span>{priorityName}</span>
                        </span>
                      </td>
                    <td className="py-3.5 px-4 whitespace-nowrap">
                      {t.isResolvedByClaude || t.status === 'Resolved' ? (
                        <a 
                          href={t.sfdcUrl} 
                          target="_blank" 
                          rel="noopener noreferrer" 
                          onClick={(e) => {
                            e.stopPropagation();
                          }}
                          className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-secondary-fixed text-on-secondary-fixed text-xs font-extrabold hover:underline cursor-pointer"
                        >
                          <span className="material-symbols-outlined text-sm">cloud_done</span>
                          <span>{t.sfdcCaseId?.startsWith('01I') ? 'Custom Object' : t.id === 'KAN-8' ? 'Equipment_Order__c' : t.sfdcCaseId?.startsWith('00Q') ? `Lead ${t.sfdcCaseId}` : t.sfdcCaseId?.startsWith('001') ? `Account ${t.sfdcCaseId}` : `Case ${t.sfdcCaseId}`}</span>
                        </a>
                      ) : t.requiresApproval || t.status === 'Awaiting Approval' ? (
                        <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-error-container text-on-error-container text-xs font-extrabold border border-error/30">
                          <span className="material-symbols-outlined text-xs">gavel</span>
                          <span>Awaiting Approval</span>
                        </span>
                      ) : (
                        <span className="px-2 py-0.5 rounded bg-surface-container text-xs text-on-surface font-medium">
                          {t.status}
                        </span>
                      )}
                    </td>
                    <td className="py-3.5 px-4 text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                      <div className="flex items-center justify-end gap-2">
                        {t.requiresApproval || t.status === 'Awaiting Approval' ? (
                          <button 
                            onClick={() => navigate('/notifications')}
                            className="px-3 py-1.5 rounded-lg bg-error text-on-error text-xs font-extrabold shadow-xs hover:bg-error/90 flex items-center gap-1.5 active:scale-95 transition-all"
                          >
                            <span className="material-symbols-outlined text-sm">gavel</span>
                            <span>Review Approval</span>
                          </button>
                        ) : (
                          <button 
                            onClick={(e) => handleResolveWithAgent(e, t.id)}
                            disabled={resolvingTicketId === t.id}
                            className="px-3 py-1.5 rounded-lg bg-primary text-on-primary text-xs font-bold shadow-xs hover:bg-primary/90 disabled:opacity-50 flex items-center gap-1.5 active:scale-95 transition-all"
                          >
                            {resolvingTicketId === t.id ? (
                              <>
                                <span className="material-symbols-outlined text-sm animate-spin">autorenew</span>
                                <span>AI Reasoning...</span>
                              </>
                            ) : (
                              <>
                                <span className="material-symbols-outlined text-sm">psychology</span>
                                <span>Run AI Agent</span>
                              </>
                            )}
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })
            ) : (
                <tr>
                  <td colSpan="6" className="py-8 text-center text-on-surface-variant font-body-md">
                    No live tickets found.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
