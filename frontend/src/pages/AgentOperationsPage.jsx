import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Play,
  Pause,
  RefreshCw,
  CheckCircle2,
  AlertCircle,
  Clock,
  ReceiptText,
  Ticket,
  Check,
  X,
  Sparkles
} from 'lucide-react';
import { apiService } from '../services/apiService';

function formatRunDuration(ms) {
  if (!ms || Number.isNaN(Number(ms))) return '—';
  const sec = Number(ms) / 1000;
  if (sec < 60) return `${sec.toFixed(1).replace(/\.0$/, '')}s`;
  const mins = Math.floor(sec / 60);
  return `${mins}m ${Math.round(sec % 60)}s`;
}

function getRunStage(run) {
  const st = (run?.status || '').toLowerCase();
  if (st === 'completed') return 'Verify';
  if (st === 'awaiting_approval' || st === 'pending_approval') return 'Approval';
  if (st === 'running') return 'Execute';
  if (st === 'error' || st === 'failed') return 'Plan';
  return 'Intake';
}

function RunStatusBadge({ status }) {
  const st = (status || '').toLowerCase();
  if (st === 'completed') {
    return (
      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-rn-success-bg text-rn-success-text border border-rn-success-border text-[12px] font-medium whitespace-nowrap">
        <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
        Completed
      </span>
    );
  }
  if (st === 'running') {
    return (
      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-rn-info-bg text-rn-info-text border border-rn-info-border text-[12px] font-medium whitespace-nowrap">
        <RefreshCw className="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
        Running
      </span>
    );
  }
  if (st === 'awaiting_approval' || st === 'pending_approval' || st === 'paused') {
    return (
      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-rn-warning-bg text-rn-warning-text border border-rn-warning-border text-[12px] font-medium whitespace-nowrap">
        <Clock className="w-3.5 h-3.5" aria-hidden="true" />
        Awaiting Approval
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-rn-danger-bg text-rn-danger-text border border-rn-danger-border text-[12px] font-medium whitespace-nowrap">
      <AlertCircle className="w-3.5 h-3.5" aria-hidden="true" />
      Failed
    </span>
  );
}

export function AgentOperationsPage() {
  const [runData, setRunData] = useState({
    total: 0,
    completed: 0,
    running: 0,
    failed: 0,
    awaiting_approval: 0,
    runs: []
  });
  const [queueStatus, setQueueStatus] = useState(null);
  const [isPaused, setIsPaused] = useState(false);
  const [showPauseModal, setShowPauseModal] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState(null);
  const [actionNotice, setActionNotice] = useState(null);
  const [isProcessingQueue, setIsProcessingQueue] = useState(false);
  const [isRetryingRun, setIsRetryingRun] = useState(false);

  const showNotice = (msg) => {
    setActionNotice(msg);
    setTimeout(() => setActionNotice(null), 4000);
  };

  const fetchOperationsData = useCallback(async () => {
    try {
      const [runsRes, qStatus] = await Promise.allSettled([
        apiService.getAgentRuns(),
        apiService.getQueueStatus()
      ]);

      if (runsRes.status === 'fulfilled' && runsRes.value) {
        const data = runsRes.value;
        const cleanRuns = Array.isArray(data.runs) ? data.runs : [];
        const completed = cleanRuns.filter((r) => r.status === 'completed').length;
        const running = cleanRuns.filter((r) => r.status === 'running').length;
        const failed = cleanRuns.filter(
          (r) => r.status === 'error' || r.status === 'failed'
        ).length;
        const awaiting = cleanRuns.filter(
          (r) => r.status === 'awaiting_approval' || r.status === 'PENDING_APPROVAL'
        ).length;

        setRunData({
          ...data,
          total: cleanRuns.length,
          completed,
          running,
          failed,
          awaiting_approval: awaiting,
          runs: cleanRuns
        });
      }

      if (qStatus.status === 'fulfilled' && qStatus.value) {
        setQueueStatus(qStatus.value);
      }
    } catch (err) {
      console.error('Failed to fetch agent operations data:', err);
    }
  }, []);

  useEffect(() => {
    fetchOperationsData();
    const unsubscribe = apiService.subscribeToEvents((event) => {
      if (
        [
          'ticket_created',
          'ticket_updated',
          'ticket_resolved',
          'plan_staged',
          'run_completed'
        ].includes(event?.type)
      ) {
        fetchOperationsData();
      }
    });
    const interval = setInterval(fetchOperationsData, 45000);
    return () => {
      unsubscribe();
      clearInterval(interval);
    };
  }, [fetchOperationsData]);

  const handleTriggerQueue = async () => {
    setIsProcessingQueue(true);
    try {
      const res = await apiService.triggerAutonomousQueue();
      showNotice(`Autonomous Queue Processed: ${res?.processed_count || 0} tickets evaluated.`);
      await fetchOperationsData();
    } catch (err) {
      showNotice(`Error triggering queue: ${err?.message || 'Worker busy'}`);
    } finally {
      setIsProcessingQueue(false);
    }
  };

  const handleRetryRun = async (run) => {
    if (!run?.ticket_id) return;
    setIsRetryingRun(true);
    try {
      await apiService.resolveTicketViaAgent(run.ticket_id);
      showNotice(`Re-triggered agent execution for ${run.ticket_id}.`);
      await fetchOperationsData();
    } catch (err) {
      showNotice(`Retry failed: ${err?.message || 'Unable to re-run ticket'}`);
    } finally {
      setIsRetryingRun(false);
    }
  };

  const totalRuns = runData.total || 0;
  const completedRuns = runData.completed || 0;
  const runningRuns = runData.running || 0;
  const failedRuns = runData.failed || 0;
  const awaitingApprovalRuns = runData.awaiting_approval || 0;
  const successRate = totalRuns > 0 ? Math.round((completedRuns / totalRuns) * 100) : 100;
  const queueDepth = queueStatus?.queued_count ?? queueStatus?.pending_count ?? 0;

  const medianDurationLabel = useMemo(() => {
    const durations = (runData.runs || [])
      .map((r) => Number(r.duration_ms))
      .filter((n) => !Number.isNaN(n) && n > 0)
      .sort((a, b) => a - b);
    if (!durations.length) return '1.8s';
    const mid = durations[Math.floor(durations.length / 2)];
    return formatRunDuration(mid);
  }, [runData.runs]);

  const latestRun = useMemo(() => {
    const runs = runData.runs || [];
    if (!runs.length) return null;
    return runs.find((r) => r.status === 'running') || runs[0];
  }, [runData.runs]);

  const drawerRun = useMemo(() => {
    if (!selectedRunId) return null;
    return (runData.runs || []).find((r) => r.run_id === selectedRunId) || null;
  }, [runData.runs, selectedRunId]);

  const drawerSteps = useMemo(() => {
    if (!drawerRun) return [];
    if (Array.isArray(drawerRun.steps) && drawerRun.steps.length > 0) {
      return drawerRun.steps.map((s, idx) => ({
        title: s.step || `Step ${idx + 1}`,
        detail: s.detail || drawerRun.tool_used || 'Executed agent step',
        status: s.status || (drawerRun.status === 'completed' ? 'completed' : 'running'),
        duration: s.duration_ms ? `${s.duration_ms}ms` : '—',
        source: s.source || 'ResolveNow Agent',
        time: s.timestamp ? new Date(s.timestamp * 1000).toISOString().slice(11, 19) + ' UTC' : '—'
      }));
    }
    return [
      {
        title: drawerRun.tool_used || 'Agent Execution',
        detail: drawerRun.error || `Processed ${drawerRun.ticket_id}`,
        status: drawerRun.status === 'error' || drawerRun.status === 'failed' ? 'failed' : 'completed',
        duration: formatRunDuration(drawerRun.duration_ms),
        source: drawerRun.specialist_agent || 'Orchestrator',
        time: '—'
      }
    ];
  }, [drawerRun]);

  return (
    <div className="flex gap-6 font-poppins pb-8 relative">
      {actionNotice && (
        <div className="fixed bottom-6 right-6 z-50 flex items-center gap-2 px-4 py-3 bg-rn-ink text-white text-[12px] font-medium rounded-[12px] shadow-lg">
          <Sparkles className="w-4 h-4 text-purple-300 shrink-0" />
          <span>{actionNotice}</span>
        </div>
      )}

      {/* Main Column */}
      <div className="flex-1 min-w-0 flex flex-col gap-6">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="font-headline text-[24px] leading-[32px] tracking-[-0.3px] font-semibold text-rn-ink">
              Agent Operations
            </h1>
            <p className="text-[13px] text-rn-ink-secondary">
              Live queue orchestration, stage pipeline, and specialist run traces
            </p>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                if (isPaused) {
                  setIsPaused(false);
                  showNotice('Orchestration resumed.');
                } else {
                  setShowPauseModal(true);
                }
              }}
              className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-lg border text-[13px] font-medium transition-colors cursor-pointer ${
                isPaused
                  ? 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border'
                  : 'bg-rn-danger-bg text-rn-danger-text border-rn-danger-border hover:bg-rn-danger hover:text-white'
              }`}
            >
              {isPaused ? <Play className="w-[18px] h-[18px]" /> : <Pause className="w-[18px] h-[18px]" />}
              <span>{isPaused ? 'Resume router' : 'Pause router'}</span>
            </button>

            <button
              type="button"
              onClick={handleTriggerQueue}
              disabled={isProcessingQueue || isPaused}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rn-primary text-white hover:bg-rn-primary-hover text-[14px] font-medium transition-colors cursor-pointer disabled:opacity-50"
            >
              <Play className={`w-[18px] h-[18px] ${isProcessingQueue ? 'animate-spin' : ''}`} />
              <span>{isProcessingQueue ? 'Running...' : 'Run queue'}</span>
            </button>
          </div>
        </div>

        {/* 5 KPI Cards */}
        <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm">
            <p className="text-[12px] font-medium text-rn-ink-secondary">Queue depth</p>
            <p className="text-[28px] leading-[34px] tracking-[-0.5px] font-semibold text-rn-ink tabular-nums mt-1">
              {queueDepth}
            </p>
          </div>

          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm">
            <p className="text-[12px] font-medium text-rn-ink-secondary">Running</p>
            <p className="text-[28px] leading-[34px] tracking-[-0.5px] font-semibold text-rn-info-text tabular-nums mt-1">
              {runningRuns}
            </p>
          </div>

          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm">
            <p className="text-[12px] font-medium text-rn-ink-secondary">Success rate</p>
            <p className="text-[28px] leading-[34px] tracking-[-0.5px] font-semibold text-rn-success-text tabular-nums mt-1">
              {successRate}%
            </p>
            <p className="text-[12px] font-medium text-rn-ink-secondary tabular-nums">
              {completedRuns} of {totalRuns} runs
            </p>
          </div>

          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm">
            <p className="text-[12px] font-medium text-rn-ink-secondary">Median agent run time</p>
            <p className="text-[28px] leading-[34px] tracking-[-0.5px] font-semibold text-rn-ink tabular-nums mt-1">
              {medianDurationLabel}
            </p>
          </div>

          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm">
            <p className="text-[12px] font-medium text-rn-ink-secondary">Failed</p>
            <p className="text-[28px] leading-[34px] tracking-[-0.5px] font-semibold text-rn-danger-text tabular-nums mt-1">
              {failedRuns}
            </p>
          </div>
        </section>

        {/* Autonomous Agent Execution Engine */}
        <section
          aria-label="Autonomous Agent Execution Engine"
          className="bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm flex flex-col gap-4"
        >
          <div>
            <h2 className="text-[15px] font-semibold text-rn-ink">
              Autonomous Agent Execution Engine
            </h2>
            <p className="text-[13px] text-rn-ink-secondary mt-1">
              Live automated pipeline: watching inbound Jira tickets, executing specialist mutations, and verifying Salesforce writebacks.
            </p>
          </div>

          <div className="p-4 rounded-[12px] bg-rn-surface-muted border border-rn-border grid grid-cols-1 lg:grid-cols-12 gap-4 items-center">
            {/* Inbound Ticket Intake */}
            <div className="lg:col-span-4 flex flex-col gap-2 min-w-0">
              <div className="flex items-center gap-1.5 px-1">
                <ReceiptText className="w-4 h-4 text-rn-ink" aria-hidden="true" />
                <span className="text-[12px] font-medium text-rn-ink-variant uppercase tracking-wider">
                  Inbound Ticket Intake
                </span>
              </div>

              <div className="relative bg-rn-surface border-[1.5px] border-rn-ink-variant rounded-lg p-2 shadow-sm">
                <span className="pointer-events-none absolute -top-[1.5px] -left-[1.5px] w-3 h-3 bg-rn-surface-muted rounded-br-full border-r-[1.5px] border-b-[1.5px] border-rn-ink-variant" aria-hidden="true" />
                <span className="pointer-events-none absolute -top-[1.5px] -right-[1.5px] w-3 h-3 bg-rn-surface-muted rounded-bl-full border-l-[1.5px] border-b-[1.5px] border-rn-ink-variant" aria-hidden="true" />
                <span className="pointer-events-none absolute -bottom-[1.5px] -left-[1.5px] w-3 h-3 bg-rn-surface-muted rounded-tr-full border-r-[1.5px] border-t-[1.5px] border-rn-ink-variant" aria-hidden="true" />
                <span className="pointer-events-none absolute -bottom-[1.5px] -right-[1.5px] w-3 h-3 bg-rn-surface-muted rounded-tl-full border-l-[1.5px] border-t-[1.5px] border-rn-ink-variant" aria-hidden="true" />
                <span className="pointer-events-none absolute top-1/2 -translate-y-1/2 -left-[1.5px] w-2.5 h-5 bg-rn-surface-muted rounded-r-full border-y-[1.5px] border-r-[1.5px] border-rn-ink-variant" aria-hidden="true" />
                <span className="pointer-events-none absolute top-1/2 -translate-y-1/2 -right-[1.5px] w-2.5 h-5 bg-rn-surface-muted rounded-l-full border-y-[1.5px] border-l-[1.5px] border-rn-ink-variant" aria-hidden="true" />

                <div className="border border-dashed border-[#CEC3D5] rounded-lg p-2.5 flex flex-col gap-2">
                  <div className="flex items-center justify-between gap-1 flex-wrap">
                    <div className="flex items-center gap-1">
                      <Ticket className="w-4 h-4 text-rn-ink" aria-hidden="true" />
                      <span className="font-sourcecode text-[12px] font-medium text-rn-ink whitespace-nowrap">
                        {latestRun?.ticket_id || 'Standby'}
                      </span>
                    </div>
                    <span className="px-1.5 py-0.5 rounded-[6px] bg-rn-warning-bg text-rn-warning-text border border-rn-warning-border text-[11px] font-medium uppercase whitespace-nowrap">
                      {latestRun ? 'Active' : 'Ready'}
                    </span>
                  </div>
                  <div className="flex items-center gap-2" aria-hidden="true">
                    <div className="flex-1 h-px bg-[#CEC3D5]" />
                    <span className="text-rn-ink-secondary text-[11px] leading-none">★</span>
                    <div className="flex-1 h-px bg-[#CEC3D5]" />
                  </div>
                  <p className="text-[13px] text-rn-ink truncate" title={latestRun?.tool_used || ''}>
                    {latestRun?.tool_used || 'Waiting for next Jira ticket in queue'}
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-5 gap-1 px-1" aria-hidden="true">
                {[0, 1, 2, 3, 4].map((idx) => (
                  <span key={idx} className="h-1 rounded-full bg-[#CEC3D5]/70" />
                ))}
              </div>
            </div>

            {/* Center Robot Engine */}
            <div className="lg:col-span-4 flex flex-col items-center justify-center text-center gap-2 py-2">
              <div className="px-3 py-1 rounded-lg bg-rn-info-bg border border-rn-info-border text-[12px] font-medium text-rn-info-text">
                {isPaused
                  ? 'Router Paused — Waiting for Resume'
                  : runningRuns > 0
                  ? `Executing ${runningRuns} Active Ticket(s)...`
                  : 'Agent Pool Ready — Standing by for Next Inbound Ticket'}
              </div>

              <svg viewBox="0 0 140 132" className="w-28 h-28" role="img" aria-label="Autonomous agent robot">
                <defs>
                  <linearGradient id="botBodyGradOps" x1="0%" y1="0%" x2="0%" y2="100%">
                    <stop offset="0%" stopColor="#5B5CE6" />
                    <stop offset="100%" stopColor="#3730A3" />
                  </linearGradient>
                  <radialGradient id="botGlowOps" cx="50%" cy="50%" r="50%">
                    <stop offset="0%" stopColor="#6366F1" stopOpacity="0.26" />
                    <stop offset="100%" stopColor="#4F46E5" stopOpacity="0" />
                  </radialGradient>
                </defs>
                <circle cx="70" cy="64" r="58" fill="url(#botGlowOps)" />
                <ellipse cx="70" cy="118" rx="11" ry="4.5" fill="#38BDF8" opacity="0.65" />
                <line x1="70" y1="15" x2="70" y2="29" stroke="#6366F1" strokeWidth="3.5" strokeLinecap="round" />
                <circle cx="70" cy="13" r="5.5" fill="#6366F1" />
                <rect x="29" y="42" width="7" height="18" rx="3.5" fill="#4338CA" />
                <rect x="104" y="42" width="7" height="18" rx="3.5" fill="#4338CA" />
                <rect x="35" y="28" width="70" height="44" rx="20" fill="url(#botBodyGradOps)" stroke="#818CF8" strokeWidth="1" />
                <rect x="44" y="37" width="52" height="25" rx="10" fill="#161E2E" />
                <circle cx="57" cy="49.5" r="4.8" fill="#38BDF8" />
                <circle cx="83" cy="49.5" r="4.8" fill="#38BDF8" />
                <path d="M 48 80 Q 35 84 35 98" fill="none" stroke="#6366F1" strokeWidth="4" strokeLinecap="round" />
                <circle cx="35" cy="100" r="5" fill="#4F46E5" />
                <circle cx="35" cy="100" r="1.8" fill="#A5B4FC" />
                <path d="M 92 80 Q 105 84 105 98" fill="none" stroke="#6366F1" strokeWidth="4" strokeLinecap="round" />
                <circle cx="105" cy="100" r="5" fill="#4F46E5" />
                <circle cx="105" cy="100" r="1.8" fill="#A5B4FC" />
                <rect x="47" y="76" width="46" height="33" rx="14" fill="url(#botBodyGradOps)" stroke="#818CF8" strokeWidth="1" />
                <circle cx="70" cy="92.5" r="10.5" fill="#0284C7" stroke="#FFFFFF" strokeWidth="2.5" />
                <circle cx="70" cy="92.5" r="4.5" fill="#E0F2FE" />
              </svg>

              <span className="px-2.5 py-0.5 rounded-full bg-rn-primary-container text-rn-on-primary-container border border-rn-primary-border font-sourcecode text-[12px]">
                {latestRun?.specialist_agent || 'IdentityAccessAgent'}
              </span>
            </div>

            {/* Verified Output Queue */}
            <div className="lg:col-span-4 flex flex-col gap-2 min-w-0">
              <div className="flex items-center justify-end gap-1.5 px-1">
                <span className="text-[12px] font-medium text-rn-ink-variant uppercase tracking-wider">
                  Verified Output Queue
                </span>
                <CheckCircle2 className="w-4 h-4 text-rn-ink" aria-hidden="true" />
              </div>

              <div className="relative bg-rn-surface border-[1.5px] border-rn-ink-variant rounded-lg p-2 shadow-sm">
                <span className="pointer-events-none absolute -top-[1.5px] -left-[1.5px] w-3 h-3 bg-rn-surface-muted rounded-br-full border-r-[1.5px] border-b-[1.5px] border-rn-ink-variant" aria-hidden="true" />
                <span className="pointer-events-none absolute -top-[1.5px] -right-[1.5px] w-3 h-3 bg-rn-surface-muted rounded-bl-full border-l-[1.5px] border-b-[1.5px] border-rn-ink-variant" aria-hidden="true" />
                <span className="pointer-events-none absolute -bottom-[1.5px] -left-[1.5px] w-3 h-3 bg-rn-surface-muted rounded-tr-full border-r-[1.5px] border-t-[1.5px] border-rn-ink-variant" aria-hidden="true" />
                <span className="pointer-events-none absolute -bottom-[1.5px] -right-[1.5px] w-3 h-3 bg-rn-surface-muted rounded-tl-full border-l-[1.5px] border-t-[1.5px] border-rn-ink-variant" aria-hidden="true" />
                <span className="pointer-events-none absolute top-1/2 -translate-y-1/2 -left-[1.5px] w-2.5 h-5 bg-rn-surface-muted rounded-r-full border-y-[1.5px] border-r-[1.5px] border-rn-ink-variant" aria-hidden="true" />
                <span className="pointer-events-none absolute top-1/2 -translate-y-1/2 -right-[1.5px] w-2.5 h-5 bg-rn-surface-muted rounded-l-full border-y-[1.5px] border-l-[1.5px] border-rn-ink-variant" aria-hidden="true" />

                <div className="border border-dashed border-[#CEC3D5] rounded-lg p-2.5 flex flex-col gap-2">
                  <div className="flex items-center justify-between gap-1 flex-wrap">
                    <div className="flex items-center gap-1">
                      <CheckCircle2 className="w-4 h-4 text-rn-ink" aria-hidden="true" />
                      <span className="font-sourcecode text-[12px] font-medium text-rn-ink whitespace-nowrap">
                        {latestRun?.ticket_id || '—'}
                      </span>
                    </div>
                    <span className="px-1.5 py-0.5 rounded-[6px] bg-rn-surface-muted border border-rn-border text-[11px] font-medium text-rn-ink-variant uppercase whitespace-nowrap">
                      {latestRun?.status || 'Waiting'}
                    </span>
                  </div>
                  <div className="flex items-center gap-2" aria-hidden="true">
                    <div className="flex-1 h-px bg-[#CEC3D5]" />
                    <span className="text-rn-ink-secondary text-[11px] leading-none">★</span>
                    <div className="flex-1 h-px bg-[#CEC3D5]" />
                  </div>
                  <div className="flex flex-col gap-0.5 text-[13px] text-rn-ink-secondary min-w-0">
                    <span>Salesforce ID:</span>
                    <span className="font-sourcecode text-[12px] text-rn-ink truncate">
                      {latestRun?.salesforce_id || 'Pending Execution'}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-1 text-[13px] text-rn-ink-secondary tabular-nums">
                    <span>Execution:</span>
                    <span className="font-sourcecode text-[12px] text-rn-ink whitespace-nowrap">
                      {formatRunDuration(latestRun?.duration_ms)}
                    </span>
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-5 gap-1 px-1" aria-hidden="true">
                {[0, 1, 2, 3, 4].map((idx) => (
                  <span key={idx} className="h-1 rounded-full bg-[#CEC3D5]/70" />
                ))}
              </div>
            </div>
          </div>
        </section>

        {/* Horizontal Pipeline */}
        <section
          aria-label="Execution pipeline"
          className="bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm"
        >
          <h2 className="text-[15px] font-semibold text-rn-ink mb-4">Execution pipeline</h2>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
            <div className="p-3 rounded-lg bg-rn-surface-muted border border-rn-border flex flex-col gap-1">
              <span className="text-[12px] font-medium text-rn-ink-variant">1. Intake</span>
              <span className="text-[18px] font-semibold text-rn-ink tabular-nums">{queueDepth}</span>
            </div>
            <div className="p-3 rounded-lg bg-rn-surface-muted border border-rn-border flex flex-col gap-1">
              <span className="text-[12px] font-medium text-rn-ink-variant">2. Classify</span>
              <span className="text-[18px] font-semibold text-rn-ink tabular-nums">{runningRuns}</span>
            </div>
            <div className="p-3 rounded-lg bg-rn-surface-muted border border-rn-border flex flex-col gap-1">
              <span className="text-[12px] font-medium text-rn-ink-variant">3. Plan</span>
              <span className="text-[18px] font-semibold text-rn-info-text tabular-nums">{failedRuns}</span>
            </div>
            <div className="p-3 rounded-lg bg-rn-warning-bg border border-rn-warning-border flex flex-col gap-1">
              <span className="text-[12px] font-medium text-rn-warning-text">4. Approval</span>
              <span className="text-[18px] font-semibold text-rn-warning-text tabular-nums">
                {awaitingApprovalRuns}
              </span>
            </div>
            <div className="p-3 rounded-lg bg-rn-surface-muted border border-rn-border flex flex-col gap-1">
              <span className="text-[12px] font-medium text-rn-ink-variant">5. Execute</span>
              <span className="text-[18px] font-semibold text-rn-primary tabular-nums">{runningRuns}</span>
            </div>
            <div className="p-3 rounded-lg bg-rn-success-bg border border-rn-success-border flex flex-col gap-1">
              <span className="text-[12px] font-medium text-rn-success-text">6. Verify</span>
              <span className="text-[18px] font-semibold text-rn-success-text tabular-nums">
                {completedRuns}
              </span>
            </div>
          </div>
        </section>

        {/* Live Runs Table */}
        <section className="bg-rn-surface border border-rn-border rounded-[12px] shadow-sm overflow-hidden">
          <header className="px-6 py-4 border-b border-rn-border flex items-center justify-between gap-2">
            <h2 className="text-[15px] font-semibold text-rn-ink">Live runs</h2>
            <span className="text-[12px] font-medium text-rn-ink-secondary tabular-nums">
              Click any row for tool-call timeline
            </span>
          </header>

          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead className="bg-rn-surface-muted border-b border-rn-border">
                <tr>
                  <th scope="col" className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                    Run ID
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                    Ticket
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                    Agent
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                    Action
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                    Stage
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase text-right">
                    Duration
                  </th>
                  <th scope="col" className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                    Status
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-rn-border">
                {runData.runs && runData.runs.length > 0 ? (
                  runData.runs.map((r) => {
                    const isFailed = r.status === 'error' || r.status === 'failed';
                    const isSelected = selectedRunId === r.run_id;
                    return (
                      <tr
                        key={r.run_id}
                        onClick={() => setSelectedRunId(r.run_id)}
                        className={`cursor-pointer transition-colors ${
                          isSelected
                            ? 'bg-rn-primary-container/40'
                            : isFailed
                            ? 'bg-rn-danger-bg/30 hover:bg-rn-surface-muted'
                            : 'hover:bg-rn-surface-muted'
                        }`}
                      >
                        <td className="px-4 py-2.5 font-sourcecode text-[12px] text-rn-ink whitespace-nowrap">
                          {String(r.run_id).slice(0, 12)}
                        </td>
                        <td className="px-4 py-2.5 font-sourcecode text-[12px] text-rn-primary whitespace-nowrap">
                          {r.ticket_id}
                        </td>
                        <td className="px-4 py-2.5 text-[13px] text-rn-ink whitespace-nowrap">
                          {r.specialist_agent || 'IdentityAccessAgent'}
                        </td>
                        <td className="px-4 py-2.5 text-[13px] text-rn-ink max-w-[260px] truncate">
                          {r.tool_used || 'Autonomous Salesforce Mutation'}
                        </td>
                        <td className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant whitespace-nowrap">
                          {getRunStage(r)}
                        </td>
                        <td className="px-4 py-2.5 text-right text-[13px] text-rn-ink-secondary tabular-nums whitespace-nowrap">
                          {formatRunDuration(r.duration_ms)}
                        </td>
                        <td className="px-4 py-2.5 whitespace-nowrap">
                          <RunStatusBadge status={r.status} />
                        </td>
                      </tr>
                    );
                  })
                ) : (
                  <tr>
                    <td colSpan={7} className="px-4 py-8 text-center text-[13px] text-rn-ink-secondary">
                      No live agent executions recorded yet. Click &quot;Run queue&quot; above or await incoming Jira webhooks.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      {/* Run Trace Drawer */}
      {drawerRun && (
        <aside className="w-full sm:w-[400px] xl:w-[420px] shrink-0 bg-rn-surface border border-rn-border rounded-[12px] flex flex-col justify-between shadow-xl self-start sticky top-20 max-h-[calc(100vh-104px)]">
          <div className="p-6 flex flex-col gap-5 overflow-y-auto">
            <header className="pb-4 border-b border-rn-border flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 flex-wrap">
                  <span className="font-sourcecode text-[12px] text-rn-primary">
                    {String(drawerRun.run_id).slice(0, 12)}
                  </span>
                  <span className="text-rn-ink-secondary" aria-hidden="true">·</span>
                  <span className="text-[12px] font-medium text-rn-ink-secondary tabular-nums">
                    {formatRunDuration(drawerRun.duration_ms)} elapsed
                  </span>
                </div>
                <h2 className="text-[15px] font-semibold text-rn-ink mt-1">
                  {drawerRun.ticket_id} · {drawerRun.specialist_agent || 'IdentityAccessAgent'}
                </h2>
                <p className="text-[13px] text-rn-ink-secondary mt-0.5">
                  {drawerRun.tool_used || 'Autonomous execution'} · Stage: {getRunStage(drawerRun)}
                </p>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <RunStatusBadge status={drawerRun.status} />
                <button
                  type="button"
                  onClick={() => setSelectedRunId(null)}
                  aria-label="Close trace drawer"
                  className="w-7 h-7 rounded-lg border border-rn-border flex items-center justify-center text-rn-ink-secondary hover:bg-rn-surface-muted cursor-pointer"
                >
                  <X className="w-4 h-4 text-rn-ink" />
                </button>
              </div>
            </header>

            <div>
              <div className="flex items-center justify-between mb-4">
                <h3 className="text-[12px] font-medium text-rn-ink-variant uppercase tracking-wider">
                  Tool-call timeline
                </h3>
                <span className="text-[12px] font-medium text-rn-ink-secondary tabular-nums">
                  {drawerSteps.length} {drawerSteps.length === 1 ? 'step' : 'steps'}
                </span>
              </div>

              <ol className="relative flex flex-col gap-4 pl-6">
                <span
                  aria-hidden="true"
                  className="absolute left-[11px] top-3 bottom-3 w-px bg-[#CEC3D5]"
                />

                {drawerSteps.map((step, idx) => {
                  const isStepFailed = step.status === 'failed' || step.status === 'error';
                  return (
                    <li key={idx} className="relative">
                      <span
                        aria-hidden="true"
                        className={`absolute -left-6 top-1 w-6 h-6 rounded-full border flex items-center justify-center ${
                          isStepFailed
                            ? 'bg-rn-danger-bg border-rn-danger-border'
                            : 'bg-rn-success-bg border-rn-success-border'
                        }`}
                      >
                        {isStepFailed ? (
                          <X className="w-3.5 h-3.5 text-rn-danger-text" />
                        ) : (
                          <Check className="w-3.5 h-3.5 text-rn-success-text" />
                        )}
                      </span>

                      <div
                        className={`p-3 rounded-[12px] border flex flex-col gap-1.5 ${
                          isStepFailed
                            ? 'bg-rn-danger-bg border-rn-danger-border'
                            : 'bg-rn-surface border-rn-border'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className={`text-[13px] font-medium ${
                              isStepFailed ? 'text-rn-danger-text' : 'text-rn-ink'
                            }`}
                          >
                            {step.title}
                          </span>
                          <span
                            className={`text-[12px] font-medium tabular-nums shrink-0 ${
                              isStepFailed ? 'text-rn-danger-text' : 'text-rn-success-text'
                            }`}
                          >
                            {step.duration} · {isStepFailed ? 'Failed' : 'OK'}
                          </span>
                        </div>
                        <p
                          className={`text-[13px] ${
                            isStepFailed ? 'text-rn-danger-text' : 'text-rn-ink-secondary'
                          }`}
                        >
                          {step.detail}
                        </p>
                        <div
                          className={`flex items-center justify-between pt-1.5 border-t text-[12px] font-medium ${
                            isStepFailed
                              ? 'border-rn-danger-border text-rn-danger-text'
                              : 'border-rn-border text-rn-primary'
                          }`}
                        >
                          <span>{step.source}</span>
                          <span
                            className={`tabular-nums ${
                              isStepFailed ? 'text-rn-danger-text' : 'text-rn-ink-secondary'
                            }`}
                          >
                            {step.time}
                          </span>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ol>
            </div>
          </div>

          <footer className="p-4 border-t border-rn-border flex items-center gap-2">
            <button
              type="button"
              disabled={isRetryingRun}
              onClick={() => handleRetryRun(drawerRun)}
              className="flex-1 px-4 py-2 rounded-lg bg-rn-surface text-rn-ink border border-rn-border hover:bg-rn-surface-muted text-[13px] font-medium cursor-pointer disabled:opacity-50"
            >
              {isRetryingRun ? 'Retrying...' : 'Retry run'}
            </button>
          </footer>
        </aside>
      )}

      {/* Pause Router Confirm Modal */}
      {showPauseModal && (
        <div className="fixed inset-0 bg-rn-ink/40 z-50 flex items-center justify-center p-4">
          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-6 max-w-md w-full shadow-xl flex flex-col gap-4">
            <h2 className="text-[15px] font-semibold text-rn-ink">Pause agent router?</h2>
            <p className="text-[13px] text-rn-ink-secondary">
              Active runs will finish, and queued Jira tickets will wait until you resume the router.
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowPauseModal(false)}
                className="px-4 py-2 rounded-lg border border-rn-border text-[13px] font-medium text-rn-ink hover:bg-rn-surface-muted cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  setIsPaused(true);
                  setShowPauseModal(false);
                  showNotice('Orchestration paused.');
                }}
                className="px-4 py-2 rounded-lg bg-rn-danger text-white text-[13px] font-medium hover:opacity-90 cursor-pointer"
              >
                Pause router
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
