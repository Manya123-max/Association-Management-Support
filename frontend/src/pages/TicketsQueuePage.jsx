import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useTickets } from '../hooks/useTickets';
import { apiService } from '../services/apiService';

const DEFAULT_PROJECT_OPTIONS = [
  { id: 'ALL', key: 'ALL', label: 'All Projects', badgeBg: 'bg-surface-container-high text-on-surface-variant' }
];


export function TicketsQueuePage() {
  const navigate = useNavigate();
  const [selectedProjectId, setSelectedProjectId] = useState('ALL');
  const [selectedStatus, setSelectedStatus] = useState('ALL');
  const [selectedPriority, setSelectedPriority] = useState('ALL');

  const { tickets, refreshTickets, loading, clearFilters } = useTickets({
    projectKey: selectedProjectId,
    status: selectedStatus,
    priority: selectedPriority
  });

  const [resolvingTicketId, setResolvingTicketId] = useState(null);
  const [isSyncing, setIsSyncing] = useState(false);
  const [projectList, setProjectList] = useState([
    { id: 'ALL', key: 'ALL', label: 'All Projects', badgeBg: 'bg-surface-container-high text-on-surface-variant' }
  ]);
  const [syncStatus, setSyncStatus] = useState({
    status: 'connected',
    is_connected: true,
    last_synced_at: new Date().toLocaleTimeString()
  });

  const handleForceSyncJira = async () => {
    setIsSyncing(true);
    await refreshTickets(true);
    const updatedStatus = await apiService.getSyncStatus();
    setSyncStatus(updatedStatus);
    setTimeout(() => setIsSyncing(false), 500);
  };

  const handleClearAllFilters = () => {
    setSelectedProjectId('ALL');
    setSelectedStatus('ALL');
    setSelectedPriority('ALL');
    clearFilters();
  };

  const hasActiveFilters = selectedProjectId !== 'ALL' || selectedStatus !== 'ALL' || selectedPriority !== 'ALL';

  useEffect(() => {
    let isMounted = true;
    async function loadInitialData() {
      const [liveProjects, statusData] = await Promise.all([
        apiService.getProjects(),
        apiService.getSyncStatus()
      ]);

      if (isMounted) {
        setSyncStatus(statusData);
        if (liveProjects && liveProjects.length > 0) {
          const formatted = [
            { id: 'ALL', key: 'ALL', label: 'All Projects', badgeBg: 'bg-surface-container-high text-on-surface-variant' },
            ...liveProjects.map(p => ({
              id: p.jira_project_key,
              key: p.jira_project_key,
              label: `${p.name} (${p.jira_project_key})`,
              enabled: p.enabled,
              badgeBg: p.enabled ? 'bg-secondary-fixed text-on-secondary-fixed font-semibold' : 'bg-surface-container-high text-on-surface-variant font-normal'
            }))
          ];
          setProjectList(formatted);
        }
      }
    }

    loadInitialData();

    // Subscribe to Real-Time SSE Events
    const unsubscribe = apiService.subscribeToEvents((event) => {
      if (['ticket_created', 'ticket_updated', 'plan_staged', 'run_completed', 'ticket_resolved', 'project_updated', 'project_status_changed'].includes(event.type)) {
        refreshTickets(true);
        apiService.getSyncStatus().then(st => isMounted && setSyncStatus(st));
      }
    });

    return () => {
      isMounted = false;
      unsubscribe();
    };
  }, []);

  const getTicketProjectId = (ticket) => {
    return (ticket.projectKey || (ticket.id || '').split('-')[0] || 'KAN').toUpperCase();
  };

  const handleResolveWithAgent = async (e, ticketId) => {
    e.stopPropagation();
    setResolvingTicketId(ticketId);
    await apiService.resolveTicketViaAgent(ticketId);
    setResolvingTicketId(null);
    if (refreshTickets) refreshTickets();
  };

  const toggleProjectAdminState = async (e, projKey, currentEnabled) => {
    e.stopPropagation();
    await apiService.toggleProjectEnabled(projKey, !currentEnabled);
    const updatedProjects = await apiService.getProjects();
    const formatted = [
      { id: 'ALL', key: 'ALL', label: 'All Projects', badgeBg: 'bg-surface-container-high text-on-surface-variant' },
      ...updatedProjects.map(p => ({
        id: p.jira_project_key,
        key: p.jira_project_key,
        label: `${p.name} (${p.jira_project_key})`,
        enabled: p.enabled,
        badgeBg: p.enabled ? 'bg-secondary-fixed text-on-secondary-fixed font-semibold' : 'bg-surface-container-high text-on-surface-variant font-normal'
      }))
    ];
    setProjectList(formatted);
    refreshTickets(true);
  };

  // Filter tickets by selected project and status/priority
  const filteredTickets = (tickets || []).filter((t) => {
    if (selectedProjectId !== 'ALL') {
      const ticketProj = getTicketProjectId(t);
      if (ticketProj !== selectedProjectId) return false;
    }
    if (selectedStatus !== 'ALL') {
      if (t.status !== selectedStatus) return false;
    }
    if (selectedPriority !== 'ALL') {
      if (t.severity !== selectedPriority && t.operationalPriority !== selectedPriority) return false;
    }
    return true;
  });

  const latestTicket = filteredTickets.length > 0 ? filteredTickets[0] : (tickets && tickets.length > 0 ? tickets[0] : null);

  const countForProject = (projObj) => {
    if (!tickets) return 0;
    if (projObj.id === 'ALL') return tickets.length;
    return tickets.filter((t) => getTicketProjectId(t) === projObj.key).length;
  };

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200">
      {/* Connection & Sync Status Banner */}
      <div className={`flex items-center justify-between px-5 py-3 rounded-xl border shadow-xs transition-all ${
        !syncStatus.is_connected 
          ? 'bg-error-container/20 border-error/30 text-error' 
          : 'bg-surface-container-lowest border-outline-variant/20 text-on-surface'
      }`}>
        <div className="flex items-center gap-3">
          <span className="relative flex h-3 w-3 shrink-0">
            <span className={`animate-ping absolute inline-flex h-full w-full rounded-full opacity-75 ${syncStatus.is_connected ? 'bg-secondary' : 'bg-error'}`}></span>
            <span className={`relative inline-flex rounded-full h-3 w-3 ${syncStatus.is_connected ? 'bg-secondary' : 'bg-error'}`}></span>
          </span>
          <div className="flex flex-col">
            <div className="flex items-center gap-2">
              <span className="font-title-sm text-title-sm font-bold">
                {syncStatus.is_connected ? 'Jira Cloud Real-Time Sync' : 'Jira Connection Unreachable'}
              </span>
              <span className={`px-2 py-0.5 rounded-full font-mono text-[10px] font-extrabold uppercase ${
                syncStatus.is_connected ? 'bg-secondary-fixed text-on-secondary-fixed' : 'bg-error text-white'
              }`}>
                {syncStatus.is_connected ? 'LIVE SQL & SSE' : 'OFFLINE / NO FALLBACK'}
              </span>
            </div>
            <span className="font-label-xs text-label-xs text-on-surface-variant">
              {syncStatus.is_connected 
                ? `Discovered Projects: ${syncStatus.discovered_projects_count || 0} (${syncStatus.enabled_projects_count || 0} Enabled) | Last Synced: ${syncStatus.last_synced_at || 'Just now'}`
                : `Error: ${syncStatus.active_error || 'Jira API unauthenticated'} | Last Synced: ${syncStatus.last_synced_at || 'Never'}`
              }
            </span>
          </div>
        </div>

        <button
          onClick={handleForceSyncJira}
          disabled={isSyncing}
          className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-surface-container-high hover:bg-surface-container text-on-surface font-label-sm text-label-sm font-semibold transition-all disabled:opacity-50"
        >
          <span className={`material-symbols-outlined text-sm ${isSyncing ? 'animate-spin' : ''}`}>sync</span>
          <span>{isSyncing ? 'Syncing...' : 'Sync Now'}</span>
        </button>
      </div>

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
            {latestTicket ? latestTicket.id : 'No Tickets'}
          </span>

          <span className="text-xs text-on-surface-variant truncate font-normal">
            {latestTicket ? `${latestTicket.title} • AI Agent Active` : 'Fetching tickets...'}
          </span>
        </div>
        <div className="flex items-center gap-4 shrink-0">
          <div className="flex items-center gap-1.5 text-xs text-on-surface-variant font-semibold">
            <span className="material-symbols-outlined text-sm text-secondary">bolt</span>
            <span>Multi-Project Tenant Sync</span>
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
            Multi-Tenant Project Partitioning Engine: Incident queue ingested and isolated by project context.
          </p>
        </div>

        {/* Quick Metrics */}
        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <button
            onClick={handleForceSyncJira}
            disabled={isSyncing || loading}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-primary text-on-primary hover:bg-primary/90 text-xs font-bold transition-all active:scale-95 disabled:opacity-50 cursor-pointer shadow-xs"
            title="Force refresh live tickets directly from Atlassian Jira Cloud"
          >
            <span className={`material-symbols-outlined text-sm ${isSyncing || loading ? 'animate-spin' : ''}`}>
              sync
            </span>
            <span>{isSyncing || loading ? 'Fetching Jira...' : 'Sync & Refresh Jira'}</span>
          </button>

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

      {/* MULTI-FILTER DROPDOWN AND CONTROLS BAR */}
      <div className="bg-surface-container-lowest p-4 rounded-xl border border-outline-variant/20 shadow-xs flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-3">
          {/* Project Context */}
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold text-on-surface-variant uppercase">Project:</span>
            <div className="relative min-w-[200px]">
              <select
                value={selectedProjectId}
                onChange={(e) => setSelectedProjectId(e.target.value)}
                className="w-full appearance-none bg-surface-container hover:bg-surface-container-high border border-outline-variant/30 rounded-xl px-3 py-2 pr-8 text-xs font-bold text-on-surface shadow-xs focus:outline-none focus:ring-2 focus:ring-secondary/50 cursor-pointer transition-all"
              >
                {projectList.map((proj) => {
                  const count = countForProject(proj);
                  return (
                    <option key={proj.id || proj.key} value={proj.id} className="py-2 text-xs font-semibold text-on-surface">
                      {proj.label} ({count})
                    </option>
                  );
                })}
              </select>
              <div className="pointer-events-none absolute inset-y-0 right-0 flex items-center px-2.5 text-on-surface-variant">
                <span className="material-symbols-outlined text-sm">unfold_more</span>
              </div>
            </div>
          </div>

          {/* Status Filter */}
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold text-on-surface-variant uppercase">Status:</span>
            <div className="relative min-w-[160px]">
              <select
                value={selectedStatus}
                onChange={(e) => setSelectedStatus(e.target.value)}
                className="w-full appearance-none bg-surface-container hover:bg-surface-container-high border border-outline-variant/30 rounded-xl px-3 py-2 pr-8 text-xs font-bold text-on-surface shadow-xs focus:outline-none focus:ring-2 focus:ring-secondary/50 cursor-pointer transition-all"
              >
                <option value="ALL">All Statuses</option>
                <option value="Open">Open</option>
                <option value="In Progress">In Progress</option>
                <option value="Awaiting Approval">Awaiting Approval</option>
                <option value="Pending Approval">Pending Approval</option>
                <option value="Resolved">Resolved</option>
                <option value="Done">Done</option>
                <option value="Needs Human">Needs Human</option>
              </select>
              <div className="pointer-events-none absolute inset-y-0 right-0 flex items-center px-2.5 text-on-surface-variant">
                <span className="material-symbols-outlined text-sm">unfold_more</span>
              </div>
            </div>
          </div>

          {/* Priority Filter */}
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold text-on-surface-variant uppercase">Priority:</span>
            <div className="relative min-w-[130px]">
              <select
                value={selectedPriority}
                onChange={(e) => setSelectedPriority(e.target.value)}
                className="w-full appearance-none bg-surface-container hover:bg-surface-container-high border border-outline-variant/30 rounded-xl px-3 py-2 pr-8 text-xs font-bold text-on-surface shadow-xs focus:outline-none focus:ring-2 focus:ring-secondary/50 cursor-pointer transition-all"
              >
                <option value="ALL">All Priorities</option>
                <option value="Critical">Critical</option>
                <option value="Highest">Highest</option>
                <option value="High">High</option>
                <option value="Medium">Medium</option>
                <option value="Low">Low</option>
              </select>
              <div className="pointer-events-none absolute inset-y-0 right-0 flex items-center px-2.5 text-on-surface-variant">
                <span className="material-symbols-outlined text-sm">unfold_more</span>
              </div>
            </div>
          </div>

          {/* Clear Filters Button */}
          {hasActiveFilters && (
            <button
              onClick={handleClearAllFilters}
              className="px-3 py-2 rounded-xl bg-surface-container-high hover:bg-surface-container text-on-surface-variant hover:text-on-surface text-xs font-semibold transition-all flex items-center gap-1 cursor-pointer"
            >
              <span className="material-symbols-outlined text-sm">filter_alt_off</span>
              <span>Clear Filters</span>
            </button>
          )}
        </div>

        <div className="px-3.5 py-2.5 rounded-xl bg-secondary text-on-secondary font-mono text-xs font-black shadow-2xs flex items-center gap-1.5 shrink-0">
          <span className="material-symbols-outlined text-sm">confirmation_number</span>
          <span>{filteredTickets.length} Issues Listed</span>
        </div>
      </div>



      {/* High-Density Incident Queue Table */}
      <div className="bg-surface-container-lowest border border-outline-variant/20 rounded-xl shadow-xs overflow-hidden flex flex-col">
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left">
            <thead>
              <tr className="bg-surface-container-low/70 text-on-surface-variant text-xs font-bold uppercase tracking-wider border-b border-outline-variant/20">
                <th className="py-3.5 px-4 font-bold">Jira Key & Project</th>
                <th className="py-3.5 px-4 font-bold">Reporter / Assignee</th>
                <th className="py-3.5 px-4 font-bold min-w-[280px]">Ticket Title & Requirement</th>
                <th className="py-3.5 px-4 font-bold">Priority</th>
                <th className="py-3.5 px-4 font-bold">Salesforce Status</th>
                <th className="py-3.5 px-4 text-right font-bold">AI Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-outline-variant/15 text-sm text-on-surface">
              {filteredTickets && filteredTickets.length > 0 ? (
                filteredTickets.map((t) => {
                  const projectId = getTicketProjectId(t);
                  const projConfig = projectList.find(p => p.id === projectId || p.key === t.projectKey) || { badgeBg: 'bg-purple-500/20 text-purple-400 border-purple-500/30' };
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
                        <div className="flex flex-col gap-1">
                          <div className="flex items-center gap-1.5">
                            <span className="material-symbols-outlined text-sm text-secondary">confirmation_number</span>
                            <span className="font-bold text-xs font-mono text-secondary hover:underline">{t.id}</span>
                          </div>
                          {/* Project Badge */}
                          <span className={`px-2 py-0.5 rounded border text-[10px] font-bold font-mono uppercase text-center max-w-fit ${projConfig.badgeBg}`}>
                            {projectId}
                          </span>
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
                              Project: {projectId} | Risk: {t.securityRisk || 'Secure'}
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
                            <span>{t.sfdcCaseId?.startsWith('01I') || t.sfdcCaseId?.startsWith('a0') ? 'Custom Object' : t.sfdcCaseId?.startsWith('00Q') ? `Lead ${t.sfdcCaseId}` : t.sfdcCaseId?.startsWith('001') ? `Account ${t.sfdcCaseId}` : `Case ${t.sfdcCaseId}`}</span>
                          </a>
                        ) : (t.requiresApproval || t.status === 'Awaiting Approval' || t.status === 'Pending Approval' || t.status === 'Waiting for Customer') ? (
                          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-error-container text-on-error-container text-xs font-extrabold border border-error/30" title="Internal Human Approval Required (Jira status: Waiting for Customer)">
                            <span className="material-symbols-outlined text-xs">gavel</span>
                            <span>Awaiting Internal Approval</span>
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 rounded bg-surface-container text-xs text-on-surface font-medium">
                            {t.status}
                          </span>
                        )}
                      </td>
                      <td className="py-3.5 px-4 text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                        <div className="flex items-center justify-end gap-2">
                          {(t.requiresApproval || t.status === 'Awaiting Approval' || t.status === 'Pending Approval' || t.status === 'Waiting for Customer') ? (
                            <button 
                              onClick={() => navigate(`/tickets/${t.id}`)}
                              className="px-3 py-1.5 rounded-lg bg-error text-on-error text-xs font-extrabold shadow-xs hover:bg-error/90 flex items-center gap-1.5 active:scale-95 transition-all cursor-pointer"
                              title="Review pending resolution plan"
                            >
                              <span className="material-symbols-outlined text-sm">gavel</span>
                              <span>Review Approval</span>
                            </button>

                          ) : (
                            <button 
                              onClick={(e) => handleResolveWithAgent(e, t.id)}
                              disabled={resolvingTicketId === t.id}
                              className="px-3 py-1.5 rounded-lg bg-primary text-on-primary text-xs font-bold shadow-xs hover:bg-primary/90 disabled:opacity-50 flex items-center gap-1.5 active:scale-95 transition-all cursor-pointer"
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
                  <td colSpan="6" className="py-12 text-center text-on-surface-variant font-body-md">
                    <div className="flex flex-col items-center justify-center gap-3">
                      <span className="material-symbols-outlined text-4xl text-outline-variant">inbox</span>
                      <div className="flex flex-col gap-1">
                        <span className="font-bold text-sm text-on-surface">No tickets match the selected filters</span>
                        <span className="text-xs text-on-surface-variant">Try adjusting your project context, status, or priority filters.</span>
                      </div>
                      {hasActiveFilters && (
                        <button
                          onClick={handleClearAllFilters}
                          className="px-3.5 py-1.5 rounded-lg bg-primary text-on-primary text-xs font-bold shadow-xs hover:bg-primary/90 transition-all cursor-pointer"
                        >
                          Reset All Filters
                        </button>
                      )}
                    </div>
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
