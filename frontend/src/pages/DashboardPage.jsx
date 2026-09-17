import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useTickets } from '../hooks/useTickets';
import { ApprovalModal } from '../components/shared/ApprovalModal';
import { apiService } from '../services/apiService';

export function DashboardPage() {
  const navigate = useNavigate();
  const { tickets, approveAction } = useTickets();
  const [selectedApprovalTicket, setSelectedApprovalTicket] = useState(null);
  const [perfData, setPerfData] = useState(null);

  useEffect(() => {
    apiService.getAutonomousPerformance().then(data => {
      if (data) setPerfData(data);
    });
  }, []);

  const totalCount = tickets ? tickets.length : 0;
  const resolvedTickets = tickets ? tickets.filter(t => t.isResolvedByClaude || t.status === 'Resolved' || (t.sfdcCaseId && (t.sfdcCaseId.startsWith('500') || t.sfdcCaseId.startsWith('00Q') || t.sfdcCaseId.startsWith('001') || t.sfdcCaseId.startsWith('01I') || t.sfdcCaseId.startsWith('a04')))) : [];
  const fallbackTickets = tickets ? tickets.filter(t => !resolvedTickets.includes(t) && (t.requiresApproval || t.status === 'Awaiting Approval' || t.status === 'fallback_to_human')) : [];

  const effectiveResolved = Math.max(resolvedTickets.length, (perfData?.autonomous_success_count || 0));
  const resolvedCount = effectiveResolved;
  const effectiveFallbacks = Math.max(fallbackTickets.length, (perfData?.fallback_count || 0));
  const effectiveOpen = Math.max(0, totalCount - effectiveResolved - effectiveFallbacks);

  const effectiveTotal = Math.max(totalCount, effectiveResolved + effectiveFallbacks + effectiveOpen);
  const autoRatePct = effectiveTotal > 0 ? Math.round((effectiveResolved / effectiveTotal) * 100) : 100;
  const fallbackRatePct = effectiveTotal > 0 ? Math.round((effectiveFallbacks / effectiveTotal) * 100) : 0;
  const openRatePct = effectiveTotal > 0 ? ((effectiveOpen / effectiveTotal) * 100).toFixed(1) : "0.0";

  const highCriticalCount = tickets ? tickets.filter(t => t.severity === 'High' || t.severity === 'Critical').length : 0;
  const criticalCount = tickets ? tickets.filter(t => t.severity === 'Critical').length : 0;
  const highCount = tickets ? tickets.filter(t => t.severity === 'High').length : 0;
  const mediumCount = tickets ? tickets.filter(t => t.severity === 'Medium').length : 0;
  const lowCount = tickets ? tickets.filter(t => t.severity === 'Low').length : 0;

  const criticalPct = totalCount > 0 ? ((criticalCount / totalCount) * 100).toFixed(1) : "0.0";
  const highPct = totalCount > 0 ? ((highCount / totalCount) * 100).toFixed(1) : "0.0";
  const mediumPct = totalCount > 0 ? ((mediumCount / totalCount) * 100).toFixed(1) : "0.0";
  const lowPct = totalCount > 0 ? ((lowCount / totalCount) * 100).toFixed(1) : "0.0";

  const openCount = effectiveOpen;

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200">
      {/* Operational Header Section */}
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4 pb-2 border-b border-outline-variant/15">
        <div className="space-y-1 min-w-0">
          <h1 className="text-2xl lg:text-3xl font-bold text-on-surface tracking-tight">AI Managed Services Dashboard</h1>
          <p className="text-sm font-normal text-on-surface-variant">
            Monitor live tickets, autonomous reasoning loops, automated resolutions, and human approval queues.
          </p>
        </div>

        {/* Live Controls Toolbar */}
        <div className="flex flex-wrap items-center gap-2 self-start lg:self-center shrink-0">
          <button
            onClick={() => window.location.reload()}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-surface-container-lowest border border-outline-variant/30 shadow-xs text-on-surface hover:bg-surface-container transition-colors text-xs font-bold"
            type="button"
          >
            <span className="material-symbols-outlined text-sm">refresh</span>
            <span>Refresh Workspace</span>
          </button>
        </div>
      </div>

      {/* 5 High-Density KPI Cards Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-4">
        {/* Metric 1: Open Jira Tickets */}
        <div className="p-4 rounded-xl bg-surface-container-lowest border border-outline-variant/20 shadow-xs flex flex-col justify-between relative overflow-hidden group hover:shadow-md transition-all">
          <div className="absolute top-0 left-0 right-0 h-1 bg-primary"></div>
          <div className="flex items-center justify-between pb-1">
            <span className="text-[11px] font-bold uppercase tracking-wider text-on-surface-variant">Jira Issues</span>
          </div>
          <div className="py-1">
            <span className="text-3xl font-bold font-mono text-on-surface">{totalCount}</span>
          </div>
          <div className="flex items-center justify-between text-[11px] font-medium text-on-surface-variant pt-2 border-t border-outline-variant/15">
            <span className="flex items-center gap-1">
              <span className="material-symbols-outlined text-xs text-secondary">cloud</span>
              <span>Atlassian</span>
            </span>
            <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-surface-container-high text-on-surface">
              Active
            </span>
          </div>
        </div>

        {/* Metric 2: High Priority Tickets */}
        <div className="p-4 rounded-xl bg-surface-container-lowest border border-outline-variant/20 shadow-xs flex flex-col justify-between relative overflow-hidden group hover:shadow-md transition-all">
          <div className="absolute top-0 left-0 right-0 h-1 bg-error"></div>
          <div className="flex items-center justify-between pb-1">
            <span className="text-[11px] font-bold uppercase tracking-wider text-error">High Priority</span>
          </div>
          <div className="py-1">
            <span className="text-3xl font-bold font-mono text-error">{highCriticalCount}</span>
          </div>
          <div className="flex items-center justify-between text-[11px] font-medium text-on-surface-variant pt-2 border-t border-outline-variant/15">
            <span>AI Triage</span>
            <span className="text-[10px] font-bold text-error uppercase">Critical Tix</span>
          </div>
        </div>

        {/* Metric 4: Automatically Resolved */}
        <div className="p-4 rounded-xl bg-surface-container-lowest border border-outline-variant/20 shadow-xs flex flex-col justify-between relative overflow-hidden group hover:shadow-md transition-all">
          <div className="absolute top-0 left-0 right-0 h-1 bg-secondary-fixed-dim"></div>
          <div className="flex items-center justify-between pb-1">
            <span className="text-[11px] font-bold uppercase tracking-wider text-on-surface-variant">Autonomous Res.</span>
          </div>
          <div className="py-1">
            <span className="text-3xl font-bold font-mono text-on-surface">{resolvedCount}</span>
          </div>
          <div className="flex items-center justify-between text-[11px] font-medium text-on-surface-variant pt-2 border-t border-outline-variant/15">
            <span>AI Reasoner</span>
            <span className="inline-flex items-center gap-0.5 text-[10px] font-bold text-secondary">
              <span className="material-symbols-outlined text-xs">task_alt</span>Salesforce
            </span>
          </div>
        </div>

        {/* Metric 5: Open Ingestion Queue */}
        <div className="p-4 rounded-xl bg-surface-container-lowest border border-outline-variant/20 shadow-xs flex flex-col justify-between relative overflow-hidden group hover:shadow-md transition-all">
          <div className="absolute top-0 left-0 right-0 h-1 bg-tertiary"></div>
          <div className="flex items-center justify-between pb-1">
            <span className="text-[11px] font-bold uppercase tracking-wider text-on-surface-variant">Open / Triage</span>
          </div>
          <div className="py-1">
            <span className="text-3xl font-bold font-mono text-on-surface">{openCount}</span>
          </div>
          <div className="flex items-center justify-between text-[11px] font-medium text-on-surface-variant pt-2 border-t border-outline-variant/15">
            <span className="flex items-center gap-1">
              <span className="material-symbols-outlined text-xs text-outline">verified_user</span>
              <span>Ready</span>
            </span>
            <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-surface-container-high text-on-surface">In Queue</span>
          </div>
        </div>

        {/* Metric 6: Avg Resolution Speed */}
        <div className="p-4 rounded-xl bg-surface-container-lowest border border-outline-variant/20 shadow-xs flex flex-col justify-between relative overflow-hidden group hover:shadow-md transition-all">
          <div className="absolute top-0 left-0 right-0 h-1 bg-primary-container"></div>
          <div className="flex items-center justify-between pb-1">
            <span className="text-[11px] font-bold uppercase tracking-wider text-on-surface-variant">Avg Res. Speed</span>
          </div>
          <div className="py-1">
            <span className="text-3xl font-bold font-mono text-secondary">1.4s</span>
          </div>
          <div className="flex items-center justify-between text-[11px] font-medium text-on-surface-variant pt-2 border-t border-outline-variant/15">
            <span>AI Execution</span>
            <span className="inline-flex items-center gap-0.5 text-[10px] font-bold text-secondary">
              <span className="material-symbols-outlined text-xs">bolt</span>Salesforce
            </span>
          </div>
        </div>
      </div>

      {/* Middle Operational Analytics: 2 Columns Bento */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left Column: Priority & Severity Breakdown (7 cols) */}
        <div className="lg:col-span-7 bg-surface-container-lowest border border-outline-variant/20 rounded-xl shadow-xs p-6 flex flex-col justify-between space-y-6">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <div className="flex items-center gap-2">
                <span className="material-symbols-outlined text-lg text-secondary">bar_chart</span>
                <h2 className="text-base font-bold text-on-surface">Priority & Severity Queue Distribution</h2>
              </div>
              <p className="text-xs font-normal text-on-surface-variant">Real-time incident velocity dynamically categorized</p>
            </div>
            <div className="flex items-center gap-2">
              <span className="text-xs font-bold px-2.5 py-1 rounded-full bg-secondary-fixed text-on-secondary-fixed">{totalCount} In Pipeline</span>
            </div>
          </div>

          <div className="space-y-3">
            {/* Dynamic Progress Bar */}
            <div className="h-3.5 w-full rounded-full bg-surface-container-low flex overflow-hidden gap-0.5 p-0.5">
              <div className="h-full bg-error rounded-l-full" style={{ width: `${criticalPct}%` }} title={`Critical: ${criticalCount} (${criticalPct}%)`}></div>
              <div className="h-full bg-surface-container-highest" style={{ width: `${highPct}%` }} title={`High: ${highCount} (${highPct}%)`}></div>
              <div className="h-full bg-secondary-fixed-dim" style={{ width: `${mediumPct}%` }} title={`Medium: ${mediumCount} (${mediumPct}%)`}></div>
              <div className="h-full bg-surface-container-high rounded-r-full" style={{ width: `${lowPct}%` }} title={`Low: ${lowCount} (${lowPct}%)`}></div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-2">
              <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col justify-between">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-error uppercase tracking-wider">Critical</span>
                  <span className="text-xs font-bold text-on-surface-variant">{criticalPct}%</span>
                </div>
                <span className="text-xl font-bold font-mono text-on-surface mt-2">{criticalCount} <span className="text-xs font-normal text-on-surface-variant font-sans">tix</span></span>
              </div>

              <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col justify-between">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-on-surface uppercase tracking-wider">High</span>
                  <span className="text-xs font-bold text-on-surface-variant">{highPct}%</span>
                </div>
                <span className="text-xl font-bold font-mono text-on-surface mt-2">{highCount} <span className="text-xs font-normal text-on-surface-variant font-sans">tix</span></span>
              </div>

              <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col justify-between">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-secondary uppercase tracking-wider">Medium</span>
                  <span className="text-xs font-bold text-on-surface-variant">{mediumPct}%</span>
                </div>
                <span className="text-xl font-bold font-mono text-on-surface mt-2">{mediumCount} <span className="text-xs font-normal text-on-surface-variant font-sans">tix</span></span>
              </div>

              <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col justify-between">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-outline uppercase tracking-wider">Low</span>
                  <span className="text-xs font-bold text-on-surface-variant">{lowPct}%</span>
                </div>
                <span className="text-xl font-bold font-mono text-on-surface mt-2">{lowCount} <span className="text-xs font-normal text-on-surface-variant font-sans">tix</span></span>
              </div>
            </div>
          </div>

          <div className="pt-2 flex items-center justify-between text-on-surface-variant text-xs font-medium border-t border-outline-variant/10">
            <span className="flex items-center gap-1.5">
              <span className="material-symbols-outlined text-sm text-secondary">offline_bolt</span>
              AI Agent Active on Jira Project KAN
            </span>
          </div>
        </div>

        {/* Right Column: AI Resolution Performance & Dynamic Breakdown (5 cols) */}
        <div className="lg:col-span-5 bg-surface-container-lowest border border-outline-variant/20 rounded-xl shadow-xs p-6 flex flex-col justify-between space-y-6">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <div className="flex items-center gap-2">
                <span className="material-symbols-outlined text-lg text-secondary">psychology</span>
                <h2 className="text-base font-bold text-on-surface">AI Autonomous Performance</h2>
              </div>
              <p className="text-xs font-normal text-on-surface-variant">{totalCount} total Jira tickets live synced</p>
            </div>
            <span className="inline-flex items-center gap-1 text-xs font-bold px-2.5 py-1 rounded-full bg-secondary-fixed text-on-secondary-fixed">
              {autoRatePct}% Autonomous
            </span>
          </div>

          {/* Donut Visualization */}
          <div className="flex items-center gap-6">
            <div className="relative w-28 h-28 flex-shrink-0 flex items-center justify-center">
              <svg className="w-full h-full -rotate-90" viewBox="0 0 36 36">
                <path className="text-surface-container-high stroke-current" d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831" fill="none" strokeWidth="3.5"></path>
                <path className="text-secondary stroke-current" d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831" fill="none" strokeDasharray={`${autoRatePct}, 100`} strokeWidth="3.5"></path>
              </svg>
              <div className="absolute flex flex-col items-center justify-center">
                <span className="text-lg font-bold font-mono text-on-surface">{autoRatePct}%</span>
                <span className="text-[10px] font-bold text-on-surface-variant uppercase">Auto</span>
              </div>
            </div>

            <div className="flex-1 space-y-2.5 min-w-0">
              <div className="flex items-center justify-between text-xs font-medium">
                <div className="flex items-center gap-2 truncate">
                  <span className="w-2.5 h-2.5 rounded-sm bg-secondary flex-shrink-0"></span>
                  <span className="text-on-surface truncate font-bold">Auto-Resolved</span>
                </div>
                <span className="text-xs font-bold text-secondary font-mono">{effectiveResolved} ({autoRatePct}%)</span>
              </div>
              <div className="flex items-center justify-between text-xs font-medium">
                <div className="flex items-center gap-2 truncate">
                  <span className="w-2.5 h-2.5 rounded-sm bg-amber-500 flex-shrink-0"></span>
                  <span className="text-on-surface truncate font-medium">Human Fallback</span>
                </div>
                <span className="text-xs font-bold text-amber-600 font-mono">{effectiveFallbacks} ({fallbackRatePct}%)</span>
              </div>
              <div className="flex items-center justify-between text-xs font-medium">
                <div className="flex items-center gap-2 truncate">
                  <span className="w-2.5 h-2.5 rounded-sm bg-surface-container-high flex-shrink-0"></span>
                  <span className="text-on-surface truncate font-medium">Open / In Triage</span>
                </div>
                <span className="text-xs font-bold text-on-surface font-mono">{effectiveOpen} ({openRatePct}%)</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Live Operational Incident Feed Table */}
      <div className="bg-surface-container-lowest border border-outline-variant/20 rounded-xl shadow-xs flex flex-col overflow-hidden">
        <div className="p-5 border-b border-outline-variant/15 bg-surface-container-low/40 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <h2 className="text-base font-bold text-on-surface">Live Operational Incident Feed</h2>
            <span className="px-2.5 py-0.5 rounded-full bg-primary-container text-on-primary-container text-xs font-bold uppercase tracking-wider">Jira Project KAN</span>
          </div>
        </div>

        {/* High-Density Incident Table */}
        <div className="w-full overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="bg-surface-container-low/70 text-on-surface-variant text-xs font-bold uppercase tracking-wider border-b border-outline-variant/20">
                <th className="py-3.5 px-4 font-bold">Jira Key</th>
                <th className="py-3.5 px-4 font-bold">Reporter</th>
                <th className="py-3.5 px-4 font-bold">Issue Title</th>
                <th className="py-3.5 px-4 font-bold">Priority</th>
                <th className="py-3.5 px-4 font-bold">Status</th>
                <th className="py-3.5 px-4 font-bold">Assigned Agent</th>
                <th className="py-3.5 px-4 font-bold">Salesforce Sync</th>
                <th className="py-3.5 px-4 font-bold text-right">Action</th>
              </tr>
            </thead>
            <tbody className="text-on-surface divide-y divide-outline-variant/15">
              {tickets && tickets.length > 0 ? (
                tickets.map((t) => (
                  <tr 
                    key={t.id}
                    className="bg-surface-container-lowest hover:bg-surface-container-low transition-colors group cursor-pointer" 
                    onClick={() => navigate(`/tickets/${t.id}`)}
                  >
                    <td className="py-3.5 px-4 whitespace-nowrap">
                      <div className="flex items-center gap-1.5">
                        <span className="material-symbols-outlined text-sm text-secondary">confirmation_number</span>
                        <span className="font-bold text-xs text-secondary hover:underline font-mono">{t.id}</span>
                      </div>
                    </td>
                    <td className="py-3.5 px-4 whitespace-nowrap font-semibold text-sm text-on-surface">{t.reporter || t.customer || 'Jira User'}</td>
                    <td className="py-3.5 px-4 max-w-md truncate font-medium text-sm text-on-surface" title={t.title}>{t.title}</td>
                    <td className="py-3.5 px-4 whitespace-nowrap">
                      <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-bold ${
                        t.severity === 'Critical' || t.severity === 'High' 
                          ? 'bg-error-container text-on-error-container' 
                          : 'bg-surface-container-highest text-on-surface'
                      }`}>
                        {t.severity === 'Critical' && <span className="w-1.5 h-1.5 rounded-full bg-error inline-block mr-1"></span>}
                        {t.severity}
                      </span>
                    </td>
                    <td className="py-3.5 px-4 whitespace-nowrap">
                      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs bg-secondary-container text-on-secondary-container font-bold">
                        {t.isResolvedByClaude || t.status === 'Resolved' ? 'Resolved' : t.status}
                      </span>
                    </td>
                    <td className="py-3.5 px-4 whitespace-nowrap">
                      <div className="flex items-center gap-1 text-xs font-semibold text-on-surface">
                        <span className="material-symbols-outlined text-sm text-secondary">smart_toy</span>
                        <span>{t.agentAssigned || 'AI Reasoner'}</span>
                      </div>
                    </td>
                    <td className="py-3.5 px-4 whitespace-nowrap">
                      {t.isResolvedByClaude || t.status === 'Resolved' ? (
                        <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs bg-secondary-fixed text-on-secondary-fixed font-bold">
                          <span className="material-symbols-outlined text-sm">cloud_done</span>
                          <span>Case {t.sfdcCaseId}</span>
                        </span>
                      ) : (
                        <span className="inline-flex items-center px-2 py-0.5 rounded text-xs bg-surface-container-high text-on-surface font-medium">SFDC Sync Pending</span>
                      )}
                    </td>
                    <td className="py-3.5 px-4 whitespace-nowrap text-right">
                      <button 
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-primary text-on-primary hover:bg-primary/90 transition-all font-bold text-xs shadow-xs active:scale-95" 
                        type="button"
                        onClick={(e) => { e.stopPropagation(); navigate(`/tickets/${t.id}`); }}
                      >
                        <span className="material-symbols-outlined text-sm">psychology</span>
                        <span>Open Workspace</span>
                      </button>
                    </td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan="8" className="py-8 text-center text-on-surface-variant font-medium">
                    No live tickets found in Jira.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {/* Footer */}
        <div className="p-4 bg-surface-container-low/60 flex flex-col sm:flex-row items-center justify-between gap-2 text-xs font-medium text-on-surface-variant border-t border-outline-variant/15">
          <div className="flex items-center gap-3">
            <span>Showing <strong className="text-on-surface font-bold">1-{totalCount}</strong> of <strong className="text-on-surface font-bold">{totalCount}</strong> live items</span>
            <span className="text-outline-variant">•</span>
            <span className="flex items-center gap-1 text-secondary font-bold">
              <span className="w-1.5 h-1.5 rounded-full bg-secondary"></span>4CE Cloud Lab Org Connected
            </span>
          </div>
        </div>
      </div>

      {/* Approval Modal */}
      <ApprovalModal
        isOpen={!!selectedApprovalTicket}
        ticket={selectedApprovalTicket}
        onClose={() => setSelectedApprovalTicket(null)}
        onApprove={(id, action) => approveAction(id, action)}
      />
    </div>
  );
}


