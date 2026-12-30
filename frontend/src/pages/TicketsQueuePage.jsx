import React, { useState, useEffect, useMemo } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  RefreshCw,
  Inbox,
  Clock,
  AlertCircle,
  CheckCircle2,
  ArrowUp,
  ArrowDown,
  Minus,
  MoreVertical,
  Paperclip,
  X,
  ArrowRight,
  Gavel,
  Sparkles
} from 'lucide-react';
import { useTickets } from '../hooks/useTickets';
import { useSearch } from '../context/SearchContext';
import { apiService } from '../services/apiService';

const PAGE_SIZE = 10;

function formatRelativeAge(dateStr) {
  if (!dateStr) return '—';
  const ts = Date.parse(dateStr);
  if (Number.isNaN(ts)) return '—';
  const diffMs = Math.max(0, Date.now() - ts);
  const mins = Math.floor(diffMs / 60000);
  if (mins < 60) return `${Math.max(1, mins)}m`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h`;
  const days = Math.floor(hrs / 24);
  return `${days}d`;
}

function getTicketProjectId(ticket) {
  return (ticket?.projectKey || (ticket?.id || '').split('-')[0] || 'KAN').toUpperCase();
}

function getReporterName(ticket) {
  if (!ticket) return 'Jira User';
  if (typeof ticket.reporter === 'object' && ticket.reporter !== null) {
    return ticket.reporter.displayName || ticket.reporter.name || 'Jira User';
  }
  return String(ticket.reporter || ticket.customer || 'Jira User');
}

function getPriorityLabel(ticket) {
  return ticket?.severity || (ticket?.operationalPriority === 'P1' ? 'High' : 'Medium');
}

function isResolvedTicket(ticket) {
  return Boolean(
    ticket?.isResolvedByClaude ||
      ['Resolved', 'Done', 'Closed'].includes(ticket?.status)
  );
}

function isAwaitingApprovalTicket(ticket) {
  return Boolean(
    ticket?.requiresApproval ||
      ticket?.status === 'Awaiting Approval' ||
      ticket?.status === 'Pending Approval'
  );
}

function PriorityCell({ priority }) {
  if (priority === 'Critical') {
    return (
      <span className="inline-flex items-center gap-1 text-rn-danger-text text-[12px] font-medium whitespace-nowrap">
        <AlertCircle className="w-3.5 h-3.5" aria-hidden="true" />
        Critical
      </span>
    );
  }
  if (priority === 'High') {
    return (
      <span className="inline-flex items-center gap-1 text-rn-warning-text text-[12px] font-medium whitespace-nowrap">
        <ArrowUp className="w-3.5 h-3.5" aria-hidden="true" />
        High
      </span>
    );
  }
  if (priority === 'Low' || priority === 'Lowest') {
    return (
      <span className="inline-flex items-center gap-1 text-rn-ink-secondary text-[12px] font-medium whitespace-nowrap">
        <ArrowDown className="w-3.5 h-3.5" aria-hidden="true" />
        {priority}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 text-rn-ink-secondary text-[12px] font-medium whitespace-nowrap">
      <Minus className="w-3.5 h-3.5" aria-hidden="true" />
      {priority || 'Medium'}
    </span>
  );
}

function StatusBadge({ ticket }) {
  if (isResolvedTicket(ticket)) {
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-rn-success-bg text-rn-success-text border border-rn-success-border text-[12px] font-medium whitespace-nowrap">
        <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
        Resolved
      </span>
    );
  }
  if (isAwaitingApprovalTicket(ticket)) {
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-rn-warning-bg text-rn-warning-text border border-rn-warning-border text-[12px] font-medium whitespace-nowrap">
        <Clock className="w-3.5 h-3.5" aria-hidden="true" />
        Awaiting approval
      </span>
    );
  }
  const label = typeof ticket?.status === 'string' && ticket.status ? ticket.status : 'In progress';
  return (
    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-rn-info-bg text-rn-info-text border border-rn-info-border text-[12px] font-medium whitespace-nowrap">
      <RefreshCw className="w-3 h-3" aria-hidden="true" />
      {label}
    </span>
  );
}

export function TicketsQueuePage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { tickets, refreshTickets, loading } = useTickets();
  const { searchTerm } = useSearch();

  const [localQuery, setLocalQuery] = useState('');
  const [selectedProjectId, setSelectedProjectId] = useState('ALL');
  const [selectedStatus, setSelectedStatus] = useState('ALL');
  const [selectedPriority, setSelectedPriority] = useState(
    () => searchParams.get('severity') || 'ALL'
  );
  const [currentPage, setCurrentPage] = useState(1);
  const [selectedIds, setSelectedIds] = useState([]);
  const [drawerTicketId, setDrawerTicketId] = useState(null);
  const [resolvingTicketId, setResolvingTicketId] = useState(null);
  const [isSyncing, setIsSyncing] = useState(false);
  const [syncError, setSyncError] = useState(null);
  const [projectList, setProjectList] = useState([
    { id: 'ALL', key: 'ALL', label: 'Project: All' }
  ]);

  useEffect(() => {
    const sev = searchParams.get('severity');
    if (sev && sev !== selectedPriority) {
      setSelectedPriority(sev);
      setCurrentPage(1);
    }
  }, [searchParams, selectedPriority]);

  useEffect(() => {
    let isMounted = true;
    async function loadInitialData() {
      try {
        const [liveProjects, statusData] = await Promise.all([
          apiService.getProjects(),
          apiService.getSyncStatus()
        ]);
        if (!isMounted) return;
        if (statusData && statusData.is_connected === false && statusData.active_error) {
          setSyncError(statusData.active_error);
        }
        if (Array.isArray(liveProjects) && liveProjects.length > 0) {
          setProjectList([
            { id: 'ALL', key: 'ALL', label: 'Project: All' },
            ...liveProjects.map((p) => ({
              id: p.jira_project_key,
              key: p.jira_project_key,
              label: `${p.jira_project_key} — ${p.name}`
            }))
          ]);
        }
      } catch (err) {
        if (isMounted) setSyncError(err?.message || 'Unable to load Jira projects');
      }
    }

    loadInitialData();

    const unsubscribe = apiService.subscribeToEvents((event) => {
      if (
        [
          'ticket_created',
          'ticket_updated',
          'plan_staged',
          'run_completed',
          'ticket_resolved',
          'project_updated',
          'project_status_changed'
        ].includes(event?.type)
      ) {
        refreshTickets(true);
      }
    });

    return () => {
      isMounted = false;
      unsubscribe();
    };
  }, [refreshTickets]);

  const handleForceSyncJira = async () => {
    setIsSyncing(true);
    setSyncError(null);
    try {
      await refreshTickets(true);
      const updatedStatus = await apiService.getSyncStatus();
      if (updatedStatus && updatedStatus.is_connected === false && updatedStatus.active_error) {
        setSyncError(updatedStatus.active_error);
      }
    } catch (err) {
      setSyncError(err?.message || 'Failed to sync Jira tickets.');
    } finally {
      setIsSyncing(false);
    }
  };

  const handleClearFilters = () => {
    setLocalQuery('');
    setSelectedProjectId('ALL');
    setSelectedStatus('ALL');
    setSelectedPriority('ALL');
    setCurrentPage(1);
    if (searchParams.has('severity')) {
      searchParams.delete('severity');
      setSearchParams(searchParams);
    }
  };

  const allTickets = useMemo(() => tickets || [], [tickets]);

  // Summary metrics
  const metrics = useMemo(() => {
    const resolved = allTickets.filter(isResolvedTicket).length;
    const open = allTickets.length - resolved;
    const awaitingApproval = allTickets.filter(isAwaitingApprovalTicket).length;
    const highOrCriticalOpen = allTickets.filter(
      (t) =>
        !isResolvedTicket(t) &&
        ['Critical', 'High', 'Highest'].includes(getPriorityLabel(t))
    ).length;
    return { open, awaitingApproval, highOrCriticalOpen, resolved };
  }, [allTickets]);

  // Filtered tickets
  const filteredTickets = useMemo(() => {
    const q = (localQuery || searchTerm || '').trim().toLowerCase();
    return allTickets.filter((t) => {
      if (selectedProjectId !== 'ALL' && getTicketProjectId(t) !== selectedProjectId) {
        return false;
      }
      if (selectedPriority !== 'ALL') {
        const p = getPriorityLabel(t).toLowerCase();
        if (p !== selectedPriority.toLowerCase()) return false;
      }
      if (selectedStatus !== 'ALL') {
        if (selectedStatus === 'Resolved' && !isResolvedTicket(t)) return false;
        else if (selectedStatus === 'Awaiting approval' && !isAwaitingApprovalTicket(t)) return false;
        else if (
          selectedStatus === 'In progress' &&
          (isResolvedTicket(t) || isAwaitingApprovalTicket(t))
        ) {
          return false;
        }
      }
      if (q) {
        const title = (typeof t.title === 'string' ? t.title : '').toLowerCase();
        const key = (t.id || '').toLowerCase();
        const reporter = getReporterName(t).toLowerCase();
        if (!key.includes(q) && !title.includes(q) && !reporter.includes(q)) {
          return false;
        }
      }
      return true;
    });
  }, [allTickets, localQuery, searchTerm, selectedProjectId, selectedPriority, selectedStatus]);

  const totalPages = Math.max(1, Math.ceil(filteredTickets.length / PAGE_SIZE));
  const safePage = Math.min(currentPage, totalPages);
  const pagedTickets = useMemo(() => {
    const start = (safePage - 1) * PAGE_SIZE;
    return filteredTickets.slice(start, start + PAGE_SIZE);
  }, [filteredTickets, safePage]);

  const drawerTicket = useMemo(
    () => allTickets.find((t) => t.id === drawerTicketId) || null,
    [allTickets, drawerTicketId]
  );

  const toggleSelectAllOnPage = (checked) => {
    const pageIds = pagedTickets.map((t) => t.id);
    if (checked) {
      setSelectedIds((prev) => Array.from(new Set([...prev, ...pageIds])));
    } else {
      setSelectedIds((prev) => prev.filter((id) => !pageIds.includes(id)));
    }
  };

  const toggleSelectRow = (id) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const handleRunAgentForTicket = async (ticketId) => {
    setResolvingTicketId(ticketId);
    try {
      await apiService.resolveTicketViaAgent(ticketId);
      if (refreshTickets) await refreshTickets(true);
    } finally {
      setResolvingTicketId(null);
    }
  };

  const handleBulkAssignAgent = async () => {
    for (const id of selectedIds) {
      const t = allTickets.find((item) => item.id === id);
      if (t && !isAwaitingApprovalTicket(t) && !isResolvedTicket(t)) {
        await handleRunAgentForTicket(id);
      }
    }
  };

  const handleExportSelected = () => {
    const rows = allTickets.filter((t) => selectedIds.includes(t.id));
    if (!rows.length) return;
    const header = ['Key', 'Title', 'Category', 'Reporter', 'Priority', 'Status', 'Agent'];
    const csvLines = [
      header.join(','),
      ...rows.map((t) =>
        [
          t.id,
          `"${String(t.title || '').replace(/"/g, '""')}"`,
          `"${String(t.clusterName?.replace(/Cluster \d+:\s*/, '') || 'General').replace(/"/g, '""')}"`,
          `"${getReporterName(t).replace(/"/g, '""')}"`,
          getPriorityLabel(t),
          isResolvedTicket(t)
            ? 'Resolved'
            : isAwaitingApprovalTicket(t)
            ? 'Awaiting approval'
            : t.status || 'In progress',
          t.specialistAgent || t.agentAssigned || 'IdentityAccessAgent'
        ].join(',')
      )
    ];
    const blob = new Blob([csvLines.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.setAttribute('download', 'resolvenow-selected-tickets.csv');
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  const allOnPageSelected =
    pagedTickets.length > 0 && pagedTickets.every((t) => selectedIds.includes(t.id));

  const startIndex = filteredTickets.length === 0 ? 0 : (safePage - 1) * PAGE_SIZE + 1;
  const endIndex = Math.min(safePage * PAGE_SIZE, filteredTickets.length);

  return (
    <div className="flex gap-6 font-poppins pb-8 relative">
      {/* Main Queue Column */}
      <div className="flex-1 min-w-0 flex flex-col gap-4">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="font-headline text-[24px] leading-[32px] tracking-[-0.3px] font-semibold text-rn-ink">
              Tickets
            </h1>
            <p className="text-[13px] text-rn-ink-secondary">
              Synced Jira support queue awaiting AI triage or verification
            </p>
          </div>

          <button
            type="button"
            onClick={handleForceSyncJira}
            disabled={isSyncing || loading}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rn-surface text-rn-ink border border-rn-border hover:bg-rn-surface-muted text-[13px] font-medium transition-colors cursor-pointer disabled:opacity-60"
          >
            <RefreshCw className={`w-[18px] h-[18px] text-rn-ink ${isSyncing || loading ? 'animate-spin' : ''}`} />
            <span>{isSyncing ? 'Syncing Jira...' : 'Sync Jira'}</span>
          </button>
        </div>

        {/* KPI Strip */}
        <section className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex items-center justify-between">
            <div>
              <p className="text-[12px] font-medium text-rn-ink-secondary">Open</p>
              <p className="text-[24px] leading-[32px] font-semibold text-rn-ink tabular-nums">
                {metrics.open}
              </p>
            </div>
            <Inbox className="w-6 h-6 text-rn-ink" aria-hidden="true" />
          </div>

          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex items-center justify-between">
            <div>
              <p className="text-[12px] font-medium text-rn-ink-secondary">Awaiting approval</p>
              <p className="text-[24px] leading-[32px] font-semibold text-rn-warning-text tabular-nums">
                {metrics.awaitingApproval}
              </p>
            </div>
            <Clock className="w-6 h-6 text-rn-ink" aria-hidden="true" />
          </div>

          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex items-center justify-between">
            <div>
              <p className="text-[12px] font-medium text-rn-ink-secondary">High or critical open</p>
              <p className="text-[24px] leading-[32px] font-semibold text-rn-danger-text tabular-nums">
                {metrics.highOrCriticalOpen}
              </p>
            </div>
            <AlertCircle className="w-6 h-6 text-rn-ink" aria-hidden="true" />
          </div>

          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex items-center justify-between">
            <div>
              <p className="text-[12px] font-medium text-rn-ink-secondary">Resolved</p>
              <p className="text-[24px] leading-[32px] font-semibold text-rn-success-text tabular-nums">
                {metrics.resolved}
              </p>
            </div>
            <CheckCircle2 className="w-6 h-6 text-rn-ink" aria-hidden="true" />
          </div>
        </section>

        {/* Sticky Filter Bar */}
        <section
          aria-label="Filter tickets"
          className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm sticky top-16 z-10 flex flex-wrap items-center justify-between gap-2"
        >
          <div className="flex flex-wrap items-center gap-2 flex-1">
            <input
              type="search"
              aria-label="Filter tickets"
              value={localQuery}
              onChange={(e) => {
                setLocalQuery(e.target.value);
                setCurrentPage(1);
              }}
              placeholder="Filter by key or title..."
              className="w-56 px-3 py-1.5 rounded-lg bg-rn-surface-muted border border-rn-border text-[13px] text-rn-ink placeholder:text-rn-ink-variant focus:bg-rn-surface focus:border-rn-primary focus:outline-none"
            />

            <select
              aria-label="Project"
              value={selectedProjectId}
              onChange={(e) => {
                setSelectedProjectId(e.target.value);
                setCurrentPage(1);
              }}
              className="px-3 py-1.5 rounded-lg bg-rn-surface border border-rn-border text-[13px] text-rn-ink cursor-pointer focus:border-rn-primary focus:outline-none"
            >
              {projectList.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>

            <select
              aria-label="Status"
              value={selectedStatus}
              onChange={(e) => {
                setSelectedStatus(e.target.value);
                setCurrentPage(1);
              }}
              className="px-3 py-1.5 rounded-lg bg-rn-surface border border-rn-border text-[13px] text-rn-ink cursor-pointer focus:border-rn-primary focus:outline-none"
            >
              <option value="ALL">Status: All</option>
              <option value="In progress">In progress</option>
              <option value="Awaiting approval">Awaiting approval</option>
              <option value="Resolved">Resolved</option>
            </select>

            <select
              aria-label="Priority"
              value={selectedPriority}
              onChange={(e) => {
                setSelectedPriority(e.target.value);
                setCurrentPage(1);
              }}
              className="px-3 py-1.5 rounded-lg bg-rn-surface border border-rn-border text-[13px] text-rn-ink cursor-pointer focus:border-rn-primary focus:outline-none"
            >
              <option value="ALL">Priority: All</option>
              <option value="Critical">Critical</option>
              <option value="High">High</option>
              <option value="Medium">Medium</option>
              <option value="Low">Low</option>
            </select>

            <button
              type="button"
              onClick={handleClearFilters}
              className="text-[12px] font-medium text-rn-primary hover:underline px-1.5 cursor-pointer"
            >
              Clear all
            </button>
          </div>
        </section>

        {/* Bulk Action Bar */}
        {selectedIds.length > 0 && (
          <div className="bg-rn-primary-container border border-rn-primary-border rounded-[12px] px-4 py-2 flex flex-wrap items-center justify-between gap-4">
            <span className="text-[13px] font-medium text-rn-on-primary-container tabular-nums">
              {selectedIds.length} {selectedIds.length === 1 ? 'ticket' : 'tickets'} selected (
              {selectedIds.slice(0, 3).join(', ')}
              {selectedIds.length > 3 ? ` +${selectedIds.length - 3}` : ''})
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleBulkAssignAgent}
                className="px-3 py-1 rounded-lg bg-rn-surface text-rn-ink border border-rn-border hover:bg-rn-surface-muted text-[12px] font-medium cursor-pointer"
              >
                Assign agent
              </button>
              <button
                type="button"
                onClick={handleExportSelected}
                className="px-3 py-1 rounded-lg bg-rn-surface text-rn-ink border border-rn-border hover:bg-rn-surface-muted text-[12px] font-medium cursor-pointer"
              >
                Export selected
              </button>
            </div>
          </div>
        )}

        {/* Loading / Error / Empty / Data States */}
        {loading && allTickets.length === 0 ? (
          <section className="bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm flex flex-col gap-3 animate-pulse">
            <div className="h-6 w-48 rounded bg-rn-surface-muted" />
            <div className="h-10 w-full rounded bg-rn-surface-muted" />
            <div className="h-10 w-full rounded bg-rn-surface-muted" />
            <div className="h-10 w-full rounded bg-rn-surface-muted" />
          </section>
        ) : syncError && allTickets.length === 0 ? (
          <section className="bg-rn-surface border border-rn-danger-border rounded-[12px] p-8 shadow-sm flex flex-col items-center justify-center text-center gap-2">
            <AlertCircle className="w-8 h-8 text-rn-danger" aria-hidden="true" />
            <h2 className="text-[15px] font-semibold text-rn-ink">Failed to load Jira tickets</h2>
            <p className="text-[13px] text-rn-ink-secondary max-w-sm">{syncError}</p>
          </section>
        ) : filteredTickets.length === 0 ? (
          <section className="bg-rn-surface border border-rn-border rounded-[12px] p-8 shadow-sm flex flex-col items-center justify-center text-center gap-2">
            <Inbox className="w-8 h-8 text-rn-ink-secondary" aria-hidden="true" />
            <h2 className="text-[15px] font-semibold text-rn-ink">No tickets match these filters</h2>
            <p className="text-[13px] text-rn-ink-secondary max-w-sm">
              Clear active filters or sync Jira to pull new support tickets.
            </p>
          </section>
        ) : (
          <section className="bg-rn-surface border border-rn-border rounded-[12px] shadow-sm overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead className="bg-rn-surface-muted border-b border-rn-border">
                  <tr>
                    <th scope="col" className="px-3 py-2.5 w-10">
                      <input
                        type="checkbox"
                        aria-label="Select all"
                        checked={allOnPageSelected}
                        onChange={(e) => toggleSelectAllOnPage(e.target.checked)}
                        className="rounded border-rn-border text-rn-primary focus:ring-rn-primary cursor-pointer"
                      />
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                      Key
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                      Title
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                      Category
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                      Reporter
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                      Priority
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                      Status
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                      Agent
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase text-right">
                      Age
                    </th>
                    <th scope="col" className="px-3 py-2.5 w-10">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-rn-border">
                  {pagedTickets.map((t) => {
                    const isChecked = selectedIds.includes(t.id);
                    const isDrawerActive = drawerTicketId === t.id;
                    const priority = getPriorityLabel(t);
                    const category =
                      t.category ||
                      t.clusterName?.replace(/Cluster \d+:\s*/, '') ||
                      'Access Control';
                    const agentName =
                      typeof (t.specialistAgent || t.agentAssigned) === 'string'
                        ? t.specialistAgent || t.agentAssigned
                        : 'IdentityAccessAgent';

                    return (
                      <tr
                        key={t.id}
                        onClick={() => setDrawerTicketId(t.id)}
                        onDoubleClick={() => navigate(`/tickets/${t.id}`)}
                        className={`cursor-pointer transition-colors ${
                          isDrawerActive || isChecked
                            ? 'bg-rn-primary-container/40 hover:bg-rn-primary-container/50'
                            : 'hover:bg-rn-surface-muted'
                        }`}
                      >
                        <td className="px-3 py-2.5" onClick={(e) => e.stopPropagation()}>
                          <input
                            type="checkbox"
                            aria-label={`Select ${t.id}`}
                            checked={isChecked}
                            onChange={() => toggleSelectRow(t.id)}
                            className="rounded border-rn-border text-rn-primary focus:ring-rn-primary cursor-pointer"
                          />
                        </td>
                        <td className="px-3 py-2.5 font-sourcecode text-[12px] font-medium text-rn-primary whitespace-nowrap">
                          {t.id}
                        </td>
                        <td
                          className="px-3 py-2.5 text-[13px] text-rn-ink max-w-[260px] truncate"
                          title={typeof t.title === 'string' ? t.title : ''}
                        >
                          {typeof t.title === 'string' ? t.title : JSON.stringify(t.title || '')}
                        </td>
                        <td className="px-3 py-2.5 text-[13px] text-rn-ink-secondary whitespace-nowrap">
                          {category}
                        </td>
                        <td className="px-3 py-2.5 text-[13px] text-rn-ink whitespace-nowrap">
                          {getReporterName(t)}
                        </td>
                        <td className="px-3 py-2.5 whitespace-nowrap">
                          <PriorityCell priority={priority} />
                        </td>
                        <td className="px-3 py-2.5 whitespace-nowrap">
                          <StatusBadge ticket={t} />
                        </td>
                        <td className="px-3 py-2.5 text-[13px] text-rn-ink whitespace-nowrap">
                          {agentName}
                        </td>
                        <td className="px-3 py-2.5 text-right text-[13px] text-rn-ink-secondary tabular-nums whitespace-nowrap">
                          {formatRelativeAge(t.createdAt || t.jira_created_at || t.updatedAt)}
                        </td>
                        <td className="px-3 py-2.5 text-right" onClick={(e) => e.stopPropagation()}>
                          <button
                            type="button"
                            onClick={() => navigate(`/tickets/${t.id}`)}
                            aria-label={`Open ${t.id} workspace`}
                            title="Open resolution workspace"
                            className="text-rn-ink-secondary hover:text-rn-ink cursor-pointer"
                          >
                            <MoreVertical className="w-[18px] h-[18px]" />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <footer className="px-4 py-2.5 border-t border-rn-border flex flex-wrap items-center justify-between gap-2">
              <span className="text-[13px] text-rn-ink-secondary tabular-nums">
                Showing {startIndex}–{endIndex} of {filteredTickets.length} tickets
              </span>

              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={safePage <= 1}
                  onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 rounded-lg border border-rn-border text-[12px] font-medium text-rn-ink-secondary hover:bg-rn-surface-muted disabled:opacity-40 cursor-pointer"
                >
                  Previous
                </button>
                {Array.from({ length: totalPages }, (_, idx) => idx + 1)
                  .slice(Math.max(0, safePage - 3), Math.min(totalPages, safePage + 2))
                  .map((pageNum) => (
                    <button
                      key={pageNum}
                      type="button"
                      aria-current={pageNum === safePage ? 'page' : undefined}
                      onClick={() => setCurrentPage(pageNum)}
                      className={`px-2.5 py-1 rounded-lg text-[12px] font-medium tabular-nums cursor-pointer ${
                        pageNum === safePage
                          ? 'bg-rn-primary-container text-rn-on-primary-container border border-rn-primary-border'
                          : 'border border-rn-border text-rn-ink hover:bg-rn-surface-muted'
                      }`}
                    >
                      {pageNum}
                    </button>
                  ))}
                <button
                  type="button"
                  disabled={safePage >= totalPages}
                  onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                  className="px-2.5 py-1 rounded-lg border border-rn-border text-[12px] font-medium text-rn-ink hover:bg-rn-surface-muted disabled:opacity-40 cursor-pointer"
                >
                  Next
                </button>
              </div>
            </footer>
          </section>
        )}
      </div>

      {/* 480px Right Detail Drawer */}
      {drawerTicket && (
        <aside className="w-full sm:w-[440px] xl:w-[480px] shrink-0 bg-rn-surface border border-rn-border rounded-[12px] flex flex-col justify-between shadow-xl self-start sticky top-20 max-h-[calc(100vh-104px)]">
          <div className="p-6 flex flex-col gap-4 overflow-y-auto">
            <header className="flex items-start justify-between gap-2 pb-4 border-b border-rn-border">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="font-sourcecode text-[12px] font-medium text-rn-primary">
                    {drawerTicket.id}
                  </span>
                  <span className="text-[11px] font-medium px-2 py-0.5 rounded bg-rn-surface-muted text-rn-ink-secondary">
                    {getTicketProjectId(drawerTicket)}
                  </span>
                </div>
                <h2 className="text-[15px] font-semibold text-rn-ink mt-1">
                  {typeof drawerTicket.title === 'string'
                    ? drawerTicket.title
                    : JSON.stringify(drawerTicket.title || '')}
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setDrawerTicketId(null)}
                aria-label="Close drawer"
                className="w-8 h-8 rounded-lg border border-rn-border flex items-center justify-center text-rn-ink-secondary hover:bg-rn-surface-muted shrink-0 cursor-pointer"
              >
                <X className="w-[18px] h-[18px] text-rn-ink" />
              </button>
            </header>

            <div className="grid grid-cols-2 gap-2">
              <div className="p-2.5 rounded-lg border border-rn-border">
                <p className="text-[12px] font-medium text-rn-ink-secondary">Reporter</p>
                <p className="text-[13px] font-medium text-rn-ink mt-1 truncate">
                  {getReporterName(drawerTicket)}
                </p>
              </div>
              <div className="p-2.5 rounded-lg border border-rn-border">
                <p className="text-[12px] font-medium text-rn-ink-secondary">Priority</p>
                <div className="mt-1">
                  <PriorityCell priority={getPriorityLabel(drawerTicket)} />
                </div>
              </div>
              <div className="col-span-2 p-2.5 rounded-lg border border-rn-border flex items-center justify-between gap-2">
                <p className="text-[12px] font-medium text-rn-ink-secondary">Current status</p>
                <StatusBadge ticket={drawerTicket} />
              </div>
            </div>

            <div>
              <h3 className="text-[12px] font-medium text-rn-ink-secondary uppercase tracking-wider mb-1">
                Description
              </h3>
              <p className="text-[13px] text-rn-ink whitespace-pre-line">
                {drawerTicket.description ||
                  drawerTicket.summary ||
                  'No ticket description provided.'}
              </p>
            </div>

            <div>
              <h3 className="text-[12px] font-medium text-rn-ink-secondary uppercase tracking-wider mb-1">
                Attachments ({Array.isArray(drawerTicket.attachments) ? drawerTicket.attachments.length : 0})
              </h3>
              {Array.isArray(drawerTicket.attachments) && drawerTicket.attachments.length > 0 ? (
                <div className="flex flex-col gap-2">
                  {drawerTicket.attachments.map((att, i) => (
                    <div
                      key={att.id || i}
                      className="p-2.5 rounded-lg border border-rn-border bg-rn-surface flex items-center justify-between gap-2"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <Paperclip className="w-[18px] h-[18px] text-rn-primary shrink-0" aria-hidden="true" />
                        <span className="text-[13px] text-rn-ink truncate">
                          {att.filename || att.name || 'attachment'}
                        </span>
                      </div>
                      {att.size && (
                        <span className="text-[12px] text-rn-ink-secondary tabular-nums shrink-0">
                          {Math.round(att.size / 1024)} KB
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-[12px] text-rn-ink-secondary">No attachments on this ticket.</p>
              )}
            </div>
          </div>

          <footer className="p-4 border-t border-rn-border bg-rn-surface flex flex-col gap-2">
            {isAwaitingApprovalTicket(drawerTicket) ? (
              <button
                type="button"
                onClick={() => navigate('/approvals')}
                className="w-full inline-flex items-center justify-center gap-2 px-4 py-2 rounded-lg bg-rn-warning-bg text-rn-warning-text border border-rn-warning-border hover:opacity-90 text-[13px] font-medium cursor-pointer"
              >
                <Gavel className="w-4 h-4" />
                <span>Review approval request</span>
              </button>
            ) : !isResolvedTicket(drawerTicket) ? (
              <button
                type="button"
                onClick={() => handleRunAgentForTicket(drawerTicket.id)}
                disabled={resolvingTicketId === drawerTicket.id}
                className="w-full inline-flex items-center justify-center gap-2 px-4 py-2 rounded-lg bg-rn-primary-container text-rn-on-primary-container border border-rn-primary-border hover:opacity-90 text-[13px] font-medium cursor-pointer disabled:opacity-50"
              >
                <Sparkles className="w-4 h-4" />
                <span>
                  {resolvingTicketId === drawerTicket.id ? 'Running AI Agent...' : 'Run AI Agent'}
                </span>
              </button>
            ) : null}

            <button
              type="button"
              onClick={() => navigate(`/tickets/${drawerTicket.id}`)}
              className="w-full inline-flex items-center justify-center gap-2 px-4 py-2 rounded-lg bg-rn-primary text-white hover:bg-rn-primary-hover text-[14px] font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rn-primary cursor-pointer"
            >
              <span>Open resolution workspace</span>
              <ArrowRight className="w-[18px] h-[18px]" aria-hidden="true" />
            </button>
          </footer>
        </aside>
      )}
    </div>
  );
}
