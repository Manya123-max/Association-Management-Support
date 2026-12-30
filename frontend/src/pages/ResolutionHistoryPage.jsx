import React, { useState, useEffect, useMemo, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  History,
  CheckCircle2,
  AlertCircle,
  AlertTriangle,
  Search,
  ExternalLink,
  Clock,
  RefreshCw,
  Database,
  Download,
  ShieldCheck,
  ShieldAlert,
  User,
  Hand,
  X,
  ArrowUpRight,
} from 'lucide-react';
import { apiService, formatSalesforceUrl } from '../services/apiService';

const PAGE_SIZE = 10;

function getRunTimestampMs(r) {
  const raw = r.started_at || r.timestamp || r.created_at;
  if (!raw) return 0;
  if (typeof raw === 'number') {
    return raw < 10000000000 ? raw * 1000 : raw;
  }
  const parsed = Date.parse(raw);
  return Number.isNaN(parsed) ? 0 : parsed;
}

function formatRunDateTime(r) {
  const ms = getRunTimestampMs(r);
  if (!ms) return '—';
  const d = new Date(ms);
  return d.toLocaleString('en-GB', {
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

function formatStepTime(ts) {
  if (!ts) return '';
  const ms = typeof ts === 'number' ? (ts < 10000000000 ? ts * 1000 : ts) : Date.parse(ts);
  if (Number.isNaN(ms)) return '';
  return new Date(ms).toLocaleTimeString('en-GB', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
}

function getActorLabel(r) {
  if (r.approver) return `AI Agent + ${r.approver}`;
  if (r.status === 'fallback_to_human') return 'Handed to engineer';
  return 'AI Agent (Auto)';
}

function getResultMeta(status) {
  const s = (status || '').toLowerCase();
  if (s === 'completed') {
    return {
      label: 'Succeeded',
      badgeClass: 'bg-rn-success-bg text-rn-success-text border-rn-success-border',
      Icon: CheckCircle2,
    };
  }
  if (s === 'error' || s === 'failed') {
    return {
      label: 'Failed',
      badgeClass: 'bg-rn-danger-bg text-rn-danger-text border-rn-danger-border',
      Icon: AlertCircle,
    };
  }
  if (s === 'fallback_to_human') {
    return {
      label: 'Handed to person',
      badgeClass: 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border',
      Icon: Hand,
    };
  }
  if (s === 'awaiting_approval' || s === 'pending_approval' || s === 'paused') {
    return {
      label: 'Awaiting approval',
      badgeClass: 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border',
      Icon: Clock,
    };
  }
  return {
    label: 'Running',
    badgeClass: 'bg-rn-info-bg text-rn-info-text border-rn-info-border',
    Icon: RefreshCw,
  };
}

function getVerificationMeta(r) {
  const s = (r.status || '').toLowerCase();
  if (r.salesforce_id) {
    return {
      label: 'Readback OK',
      badgeClass: 'bg-rn-success-bg text-rn-success-text border-rn-success-border',
      Icon: ShieldCheck,
    };
  }
  if (s === 'error' || s === 'failed') {
    return {
      label: 'Rolled back',
      badgeClass: 'bg-rn-danger-bg text-rn-danger-text border-rn-danger-border',
      Icon: ShieldAlert,
    };
  }
  if (s === 'fallback_to_human') {
    return {
      label: 'Manual',
      badgeClass: 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border',
      Icon: User,
    };
  }
  return {
    label: 'Pending',
    badgeClass: 'bg-rn-surface-muted text-rn-ink-secondary border-rn-border',
    Icon: Clock,
  };
}

export function ResolutionHistoryPage() {
  const navigate = useNavigate();
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Filters
  const [searchTerm, setSearchTerm] = useState('');
  const [dateFilter, setDateFilter] = useState('ALL'); // 'ALL' | '30D' | '7D' | '24H'
  const [agentFilter, setAgentFilter] = useState('ALL');
  const [actorFilter, setActorFilter] = useState('ALL');
  const [resultFilter, setResultFilter] = useState('ALL');
  const [currentPage, setCurrentPage] = useState(1);

  // Drawer
  const [selectedRun, setSelectedRun] = useState(null);

  const fetchRunHistory = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const data = await apiService.getAgentRuns();
      if (data && Array.isArray(data.runs)) {
        setRuns(data.runs);
      } else {
        setRuns([]);
      }
    } catch (err) {
      console.error('Failed to fetch resolution run history:', err);
      setError('Failed to load resolution audit history from backend.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchRunHistory();
  }, [fetchRunHistory]);

  const availableAgents = useMemo(() => {
    const set = new Set();
    runs.forEach((r) => {
      const a = r.agent_assigned || r.tool_used;
      if (a) set.add(a);
    });
    return Array.from(set).sort();
  }, [runs]);

  const availableActors = useMemo(() => {
    const set = new Set();
    runs.forEach((r) => set.add(getActorLabel(r)));
    return Array.from(set).sort();
  }, [runs]);

  const filteredRuns = useMemo(() => {
    const nowMs = Date.now();
    const query = searchTerm.trim().toLowerCase();

    return runs.filter((r) => {
      if (query) {
        const tid = (r.ticket_id || '').toLowerCase();
        const rid = (r.run_id || '').toLowerCase();
        const sfid = (r.salesforce_id || '').toLowerCase();
        const agent = (r.agent_assigned || r.tool_used || '').toLowerCase();
        const summary = (r.summary || r.title || '').toLowerCase();
        if (
          !tid.includes(query) &&
          !rid.includes(query) &&
          !sfid.includes(query) &&
          !agent.includes(query) &&
          !summary.includes(query)
        ) {
          return false;
        }
      }

      if (dateFilter !== 'ALL') {
        const tsMs = getRunTimestampMs(r);
        const windowMs =
          dateFilter === '24H'
            ? 24 * 60 * 60 * 1000
            : dateFilter === '7D'
            ? 7 * 24 * 60 * 60 * 1000
            : 30 * 24 * 60 * 60 * 1000;
        if (!tsMs || nowMs - tsMs > windowMs) return false;
      }

      if (agentFilter !== 'ALL') {
        const a = r.agent_assigned || r.tool_used || '';
        if (a !== agentFilter) return false;
      }

      if (actorFilter !== 'ALL') {
        if (getActorLabel(r) !== actorFilter) return false;
      }

      if (resultFilter !== 'ALL') {
        const s = (r.status || '').toLowerCase();
        if (resultFilter === 'completed' && s !== 'completed') return false;
        if (resultFilter === 'failed' && s !== 'error' && s !== 'failed') return false;
        if (resultFilter === 'fallback' && s !== 'fallback_to_human') return false;
        if (
          resultFilter === 'awaiting' &&
          s !== 'awaiting_approval' &&
          s !== 'pending_approval' &&
          s !== 'paused'
        ) {
          return false;
        }
      }

      return true;
    });
  }, [runs, searchTerm, dateFilter, agentFilter, actorFilter, resultFilter]);

  useEffect(() => {
    setCurrentPage(1);
  }, [searchTerm, dateFilter, agentFilter, actorFilter, resultFilter]);

  const totalPages = Math.max(1, Math.ceil(filteredRuns.length / PAGE_SIZE));
  const safePage = Math.min(currentPage, totalPages);
  const paginatedRuns = useMemo(() => {
    const start = (safePage - 1) * PAGE_SIZE;
    return filteredRuns.slice(start, start + PAGE_SIZE);
  }, [filteredRuns, safePage]);

  // KPI metrics derived from persisted runs
  const completedCount = useMemo(
    () => runs.filter((r) => r.status === 'completed').length,
    [runs]
  );
  const failedCount = useMemo(
    () => runs.filter((r) => r.status === 'error' || r.status === 'failed').length,
    [runs]
  );
  const handedCount = useMemo(
    () => runs.filter((r) => r.status === 'fallback_to_human').length,
    [runs]
  );
  const verifiedSfCount = useMemo(
    () => runs.filter((r) => Boolean(r.salesforce_id)).length,
    [runs]
  );

  const successRate = runs.length > 0 ? Math.round((completedCount / runs.length) * 100) : 0;
  const verifiedRate =
    completedCount > 0 ? Math.min(100, Math.round((verifiedSfCount / completedCount) * 100)) : 0;

  const handleExportCsv = () => {
    const headers = [
      'Time',
      'Run ID',
      'Ticket',
      'Actor',
      'Agent / Tool',
      'Summary',
      'Salesforce ID',
      'Status',
    ];
    const escapeCsv = (val) => `"${String(val ?? '').replace(/"/g, '""')}"`;
    const rows = filteredRuns.map((r) => [
      formatRunDateTime(r),
      r.run_id || '',
      r.ticket_id || '',
      getActorLabel(r),
      r.agent_assigned || r.tool_used || '',
      r.summary || r.title || '',
      r.salesforce_id || '',
      r.status || '',
    ]);
    const csv = [headers.map(escapeCsv).join(','), ...rows.map((row) => row.map(escapeCsv).join(','))].join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `audit-history-${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  const startDisplay = filteredRuns.length === 0 ? 0 : (safePage - 1) * PAGE_SIZE + 1;
  const endDisplay = Math.min(safePage * PAGE_SIZE, filteredRuns.length);

  return (
    <div className="w-full max-w-[1440px] mx-auto space-y-6 pb-12 font-poppins">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-headline text-[24px] leading-[32px] font-semibold tracking-[-0.3px] text-rn-ink">
            Audit History
          </h1>
          <p className="text-[13px] leading-[18px] text-rn-ink-secondary mt-0.5">
            Persisted execution ledger of Jira tickets processed by AI agents and verified in Salesforce.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={fetchRunHistory}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-[8px] bg-rn-surface text-rn-ink border border-rn-border hover:bg-rn-surface-muted text-[13px] font-medium transition-colors cursor-pointer"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
          <button
            type="button"
            onClick={handleExportCsv}
            disabled={filteredRuns.length === 0}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-[8px] bg-rn-primary hover:bg-rn-primary-hover text-white text-[13px] font-medium transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <Download className="w-4 h-4" />
            <span>Export CSV</span>
          </button>
        </div>
      </div>

      {/* 4 KPI Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-5">
        <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <span className="text-[13px] font-medium text-rn-ink-secondary">Runs</span>
            <span className="w-8 h-8 rounded-[8px] bg-rn-primary-container text-rn-primary border border-rn-primary-border flex items-center justify-center">
              <Database className="w-4 h-4" />
            </span>
          </div>
          <p className="text-[28px] leading-[34px] font-semibold tracking-[-0.5px] text-rn-ink tabular-nums">
            {runs.length}
          </p>
          <p className="text-[12px] text-rn-ink-secondary">Recorded in persisted ledger</p>
        </div>

        <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <span className="text-[13px] font-medium text-rn-ink-secondary">Succeeded</span>
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[6px] bg-rn-success-bg text-rn-success-text border border-rn-success-border text-[12px] font-medium tabular-nums">
              <CheckCircle2 className="w-3.5 h-3.5" />
              <span>{successRate}%</span>
            </span>
          </div>
          <p className="text-[28px] leading-[34px] font-semibold tracking-[-0.5px] text-rn-ink tabular-nums">
            {completedCount}
          </p>
          <p className="text-[12px] text-rn-ink-secondary">Completed without error</p>
        </div>

        <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <span className="text-[13px] font-medium text-rn-ink-secondary">
              Verified in Salesforce
            </span>
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[6px] bg-rn-success-bg text-rn-success-text border border-rn-success-border text-[12px] font-medium">
              <ShieldCheck className="w-3.5 h-3.5" />
              <span>Readback</span>
            </span>
          </div>
          <p className="text-[28px] leading-[34px] font-semibold tracking-[-0.5px] text-rn-ink tabular-nums">
            {verifiedSfCount} of {completedCount || runs.length}
          </p>
          <p className="text-[12px] text-rn-ink-secondary">
            {verifiedRate}% state verified post-run
          </p>
        </div>

        <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <span className="text-[13px] font-medium text-rn-ink-secondary">Failed</span>
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[6px] bg-rn-danger-bg text-rn-danger-text border border-rn-danger-border text-[12px] font-medium">
              <AlertCircle className="w-3.5 h-3.5" />
              <span>Review</span>
            </span>
          </div>
          <p className="text-[28px] leading-[34px] font-semibold tracking-[-0.5px] text-rn-ink tabular-nums">
            {failedCount}
          </p>
          <p className="text-[12px] text-rn-ink-secondary">{handedCount} handed to person</p>
        </div>
      </div>

      {/* Error Banner */}
      {error && (
        <div className="p-3.5 rounded-[10px] bg-rn-danger-bg border border-rn-danger-border text-rn-danger-text text-[13px] font-medium flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Filter Bar */}
      <div className="bg-rn-surface border border-rn-border rounded-[12px] p-3.5 shadow-sm flex flex-wrap items-center gap-2.5">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-rn-ink-secondary pointer-events-none" />
          <input
            type="search"
            aria-label="Filter by ticket or ID"
            placeholder="Filter by ticket (e.g. KAN-5, CRAFT-18)..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="w-full pl-9 pr-3 py-2 rounded-[8px] bg-rn-surface-muted border border-rn-border text-[13px] text-rn-ink placeholder:text-rn-ink-secondary focus:bg-rn-surface focus:border-rn-primary focus:outline-none"
          />
        </div>

        <select
          aria-label="Date range"
          value={dateFilter}
          onChange={(e) => setDateFilter(e.target.value)}
          className="px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer"
        >
          <option value="ALL">All time</option>
          <option value="30D">Last 30 days</option>
          <option value="7D">Last 7 days</option>
          <option value="24H">Last 24 hours</option>
        </select>

        <select
          aria-label="Agent filter"
          value={agentFilter}
          onChange={(e) => setAgentFilter(e.target.value)}
          className="px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer max-w-[200px]"
        >
          <option value="ALL">All agents</option>
          {availableAgents.map((agent) => (
            <option key={agent} value={agent}>
              {agent}
            </option>
          ))}
        </select>

        <select
          aria-label="Actor filter"
          value={actorFilter}
          onChange={(e) => setActorFilter(e.target.value)}
          className="px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer"
        >
          <option value="ALL">All actors</option>
          {availableActors.map((actor) => (
            <option key={actor} value={actor}>
              {actor}
            </option>
          ))}
        </select>

        <select
          aria-label="Result filter"
          value={resultFilter}
          onChange={(e) => setResultFilter(e.target.value)}
          className="px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer"
        >
          <option value="ALL">All results</option>
          <option value="completed">Succeeded</option>
          <option value="failed">Failed</option>
          <option value="fallback">Handed to person</option>
          <option value="awaiting">Awaiting approval</option>
        </select>
      </div>

      {/* Audit Ledger Table */}
      <div className="bg-rn-surface border border-rn-border rounded-[12px] shadow-sm overflow-hidden">
        <div className="px-4 py-3 border-b border-rn-border flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <History className="w-4 h-4 text-rn-ink" />
            <h2 className="text-[15px] font-semibold text-rn-ink">Execution Ledger</h2>
            <span className="px-2.5 py-0.5 rounded-full bg-rn-surface-muted border border-rn-border text-[12px] font-medium text-rn-ink-variant tabular-nums">
              {filteredRuns.length} runs
            </span>
          </div>
          <p className="text-[12px] text-rn-ink-secondary">
            Click any row to inspect execution details and timeline
          </p>
        </div>

        {loading ? (
          <div className="p-12 text-center text-[13px] font-medium text-rn-ink-secondary flex items-center justify-center gap-2">
            <RefreshCw className="w-4 h-4 animate-spin text-rn-primary" />
            <span>Loading audit ledger...</span>
          </div>
        ) : paginatedRuns.length === 0 ? (
          <div className="p-12 text-center flex flex-col items-center gap-2">
            <Clock className="w-7 h-7 text-rn-ink-secondary/40" />
            <p className="text-[14px] font-semibold text-rn-ink">No matching audit runs</p>
            <p className="text-[12px] text-rn-ink-secondary max-w-sm">
              {runs.length === 0
                ? 'Runs will populate here automatically as tickets are processed by AI agents.'
                : 'Try clearing or adjusting your search and filter selections.'}
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead className="bg-rn-surface-muted border-b border-rn-border">
                <tr>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase tracking-wider">
                    Time
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase tracking-wider">
                    Ticket
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase tracking-wider">
                    Actor
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase tracking-wider">
                    Agent &amp; Action
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase tracking-wider">
                    Verification
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase tracking-wider">
                    Result
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase tracking-wider text-right">
                    Details
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-rn-border">
                {paginatedRuns.map((r, idx) => {
                  const verification = getVerificationMeta(r);
                  const VerificationIcon = verification.Icon;
                  const result = getResultMeta(r.status);
                  const ResultIcon = result.Icon;

                  return (
                    <tr
                      key={r.run_id || idx}
                      onClick={() => setSelectedRun(r)}
                      className="hover:bg-rn-surface-muted/60 cursor-pointer transition-colors"
                    >
                      <td className="px-4 py-3 text-[13px] text-rn-ink-secondary tabular-nums whitespace-nowrap">
                        {formatRunDateTime(r)}
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span className="font-sourcecode text-[12px] font-medium text-rn-primary">
                          {r.ticket_id || '—'}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-[13px] text-rn-ink whitespace-nowrap">
                        {getActorLabel(r)}
                      </td>
                      <td className="px-4 py-3 min-w-[240px]">
                        <p className="text-[13px] text-rn-ink font-medium truncate max-w-[360px]">
                          {r.summary || r.title || r.tool_used || 'Autonomous execution'}
                        </p>
                        <p className="font-sourcecode text-[11px] text-rn-ink-secondary mt-0.5">
                          {r.run_id ? `RUN-${String(r.run_id).slice(0, 8)}` : 'RUN'}
                          {r.agent_assigned || r.tool_used
                            ? ` · ${r.agent_assigned || r.tool_used}`
                            : ''}
                        </p>
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span
                          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-[6px] border text-[12px] font-medium ${verification.badgeClass}`}
                        >
                          <VerificationIcon className="w-3.5 h-3.5" />
                          <span>{verification.label}</span>
                        </span>
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span
                          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-[6px] border text-[12px] font-medium ${result.badgeClass}`}
                        >
                          <ResultIcon className="w-3.5 h-3.5" />
                          <span>{result.label}</span>
                        </span>
                      </td>
                      <td className="px-4 py-3 text-right whitespace-nowrap">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setSelectedRun(r);
                          }}
                          className="px-2.5 py-1 rounded-[6px] bg-rn-surface border border-rn-border text-rn-ink hover:bg-rn-surface-muted text-[12px] font-medium cursor-pointer transition-colors"
                        >
                          Inspect
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {/* Pagination Footer */}
        {filteredRuns.length > 0 && (
          <div className="px-4 py-3 border-t border-rn-border flex items-center justify-between">
            <p className="text-[12px] text-rn-ink-secondary tabular-nums">
              Showing {startDisplay}–{endDisplay} of {filteredRuns.length} runs
            </p>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={safePage <= 1}
                onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                className="px-3 py-1 rounded-[6px] border border-rn-border bg-rn-surface text-[12px] font-medium text-rn-ink hover:bg-rn-surface-muted disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={safePage >= totalPages}
                onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                className="px-3 py-1 rounded-[6px] border border-rn-border bg-rn-surface text-[12px] font-medium text-rn-ink hover:bg-rn-surface-muted disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
              >
                Next
              </button>
            </div>
          </div>
        )}
      </div>

      {/* 480px Inspection Drawer */}
      {selectedRun && (
        <div
          className="fixed inset-0 z-40 flex justify-end bg-rn-ink/30"
          onClick={() => setSelectedRun(null)}
        >
          <aside
            aria-label="Audit record detail"
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-[480px] bg-rn-surface border-l border-rn-border h-full flex flex-col justify-between shadow-lg"
          >
            {/* Drawer Header */}
            <div className="p-5 border-b border-rn-border flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="font-sourcecode text-[12px] font-medium text-rn-primary">
                  {selectedRun.ticket_id || '—'} · RUN-
                  {String(selectedRun.run_id || '').slice(0, 8)}
                </p>
                <h2 className="text-[15px] font-semibold text-rn-ink mt-1 leading-snug">
                  {selectedRun.summary || selectedRun.title || selectedRun.tool_used || 'Execution Detail'}
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setSelectedRun(null)}
                aria-label="Close drawer"
                className="w-8 h-8 rounded-[6px] border border-rn-border bg-rn-surface hover:bg-rn-surface-muted flex items-center justify-center shrink-0 cursor-pointer"
              >
                <X className="w-4 h-4 text-rn-ink" />
              </button>
            </div>

            {/* Drawer Body */}
            <div className="flex-1 overflow-y-auto p-5 space-y-5">
              {/* Actor & Target */}
              <div className="p-4 rounded-[12px] bg-rn-surface-muted border border-rn-border space-y-1.5">
                <p className="text-[11px] font-semibold text-rn-ink-variant uppercase tracking-wider">
                  Actor &amp; Target
                </p>
                <p className="text-[13px] font-medium text-rn-ink">
                  {getActorLabel(selectedRun)}
                </p>
                <p className="text-[12px] text-rn-ink-secondary">
                  Agent / Tool: {selectedRun.agent_assigned || selectedRun.tool_used || 'Autonomous Reasoner'}
                </p>
                {selectedRun.duration_ms != null && (
                  <p className="text-[12px] text-rn-ink-secondary tabular-nums">
                    Duration: {(selectedRun.duration_ms / 1000).toFixed(1)}s
                  </p>
                )}
                {selectedRun.salesforce_id && (
                  <div className="pt-1">
                    <a
                      href={formatSalesforceUrl(selectedRun.salesforce_id, selectedRun.salesforce_url)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 font-sourcecode text-[12px] text-rn-primary hover:underline"
                    >
                      <span>SF Record: {selectedRun.salesforce_id}</span>
                      <ExternalLink className="w-3 h-3" />
                    </a>
                  </div>
                )}
              </div>

              {/* Outcome / Error */}
              {selectedRun.error ? (
                <div>
                  <h3 className="text-[13px] font-semibold text-rn-ink mb-2">
                    Failure Reason
                  </h3>
                  <div className="p-3 rounded-[10px] bg-rn-danger-bg border border-rn-danger-border">
                    <p className="font-sourcecode text-[12px] text-rn-danger-text break-words">
                      {selectedRun.error}
                    </p>
                  </div>
                </div>
              ) : (
                <div>
                  <h3 className="text-[13px] font-semibold text-rn-ink mb-2">
                    Execution Outcome
                  </h3>
                  <div className="border border-rn-border rounded-[10px] overflow-hidden">
                    <div className="p-3 bg-rn-surface-muted border-b border-rn-border">
                      <p className="text-[11px] font-semibold text-rn-ink-secondary uppercase">
                        Tool Executed
                      </p>
                      <p className="font-sourcecode text-[12px] text-rn-ink mt-0.5">
                        {selectedRun.tool_used || selectedRun.agent_assigned || 'Recorded'}
                      </p>
                    </div>
                    <div className="p-3 bg-rn-success-bg">
                      <p className="text-[11px] font-semibold text-rn-success-text uppercase">
                        Verification State
                      </p>
                      <p className="font-sourcecode text-[12px] text-rn-ink mt-0.5">
                        {selectedRun.salesforce_id
                          ? `Verified Salesforce Record: ${selectedRun.salesforce_id}`
                          : `Status: ${selectedRun.status || 'completed'}`}
                      </p>
                    </div>
                  </div>
                </div>
              )}

              {/* Execution Timeline */}
              {Array.isArray(selectedRun.steps) && selectedRun.steps.length > 0 && (
                <div>
                  <h3 className="text-[13px] font-semibold text-rn-ink mb-3">
                    Execution Timeline
                  </h3>
                  <ol className="space-y-3 border-l-2 border-rn-border pl-4 ml-1.5">
                    {selectedRun.steps.map((st, idx) => {
                      const isDone = st.status === 'completed';
                      const isFailed = st.status === 'error' || st.status === 'failed';
                      return (
                        <li key={st.code || idx}>
                          <p
                            className={`text-[12px] font-semibold ${
                              isFailed
                                ? 'text-rn-danger-text'
                                : isDone
                                ? 'text-rn-success-text'
                                : 'text-rn-ink'
                            }`}
                          >
                            {st.timestamp ? `${formatStepTime(st.timestamp)} · ` : ''}
                            {st.step}
                          </p>
                          {st.detail && (
                            <p className="text-[12px] text-rn-ink-secondary mt-0.5">
                              {st.detail}
                            </p>
                          )}
                        </li>
                      );
                    })}
                  </ol>
                </div>
              )}
            </div>

            {/* Drawer Footer */}
            <div className="p-4 border-t border-rn-border flex items-center justify-between gap-2">
              {selectedRun.ticket_id ? (
                <button
                  type="button"
                  onClick={() => navigate(`/tickets/${selectedRun.ticket_id}`)}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-[8px] bg-rn-primary hover:bg-rn-primary-hover text-white text-[13px] font-medium cursor-pointer transition-colors"
                >
                  <span>Open Workspace</span>
                  <ArrowUpRight className="w-4 h-4" />
                </button>
              ) : (
                <span />
              )}
              <button
                type="button"
                onClick={() => setSelectedRun(null)}
                className="px-4 py-2 rounded-[8px] border border-rn-border bg-rn-surface text-rn-ink hover:bg-rn-surface-muted text-[13px] font-medium cursor-pointer"
              >
                Close
              </button>
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
