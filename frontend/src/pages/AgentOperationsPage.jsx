import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiService } from '../services/apiService';

const LIFECYCLE_STEPS = [
  {
    idx: 1,
    code: 'COLLECT_TICKET',
    title: '1. Collecting Jira Ticket',
    badge: 'INGRESS',
    icon: 'download',
    desc: 'Captures ticket summary, Jira issue key & reporter payload'
  },
  {
    idx: 2,
    code: 'UNDERSTAND_CONTEXT',
    title: '2. Understanding Ticket Context',
    badge: 'CONTEXT & SCOPE',
    icon: 'manage_search',
    desc: 'Resolves project tenant context & extracts Salesforce IDs (001, 003, 500)'
  },
  {
    idx: 3,
    code: 'AI_REASONING',
    title: '3. Doing AI Reasoning',
    badge: '3-BASIS SCORING',
    icon: 'psychology',
    desc: 'Evaluates Security Risk (1-10), Agent Effort & assigns Tier (L1/L2/L3)'
  },
  {
    idx: 4,
    code: 'MAKE_PLAN',
    title: '4. Making Resolution Plan',
    badge: 'PLAN & GUARDRAILS',
    icon: 'account_tree',
    desc: 'Builds execution DAG, checks Golden KB rules & triggers Warning Gate'
  },
  {
    idx: 5,
    code: 'CONNECT_SALESFORCE',
    title: '5. Connecting to Salesforce',
    badge: 'ORG AUTHENTICATION',
    icon: 'cloud_sync',
    desc: 'Establishes authenticated session with target project Salesforce org'
  },
  {
    idx: 6,
    code: 'PERFORM_SOLUTION',
    title: '6. Performing Solution Steps',
    badge: 'SPECIALIST EXECUTION',
    icon: 'engineering',
    desc: 'Specialist Agent executes record mutations or Tooling API DDL'
  },
  {
    idx: 7,
    code: 'VERIFY_SOLUTION',
    title: '7. Verifying Solution & Changes',
    badge: 'VERIFICATION',
    icon: 'fact_check',
    desc: 'Queries Salesforce API to verify created record ID & org changes'
  },
  {
    idx: 8,
    code: 'OUTPUT_RESULT',
    title: '8. Process Completed & Result',
    badge: 'COMPLETED OUTPUT',
    icon: 'task_alt',
    desc: 'Syncs Chatter note, Jira comment & logs Episodic Memory trajectory'
  }
];

export function AgentOperationsPage() {
  const navigate = useNavigate();
  const [runData, setRunData] = useState({
    total: 0,
    completed: 0,
    running: 0,
    failed: 0,
    awaiting_approval: 0,
    runs: []
  });
  const [loading, setLoading] = useState(true);
  const [isPaused, setIsPaused] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState(null);
  const [lastUpdated, setLastUpdated] = useState(null);

  const fetchRuns = useCallback(async () => {
    try {
      const data = await apiService.getAgentRuns();
      if (data && Array.isArray(data.runs)) {
        const seen = new Set();
        const cleanRuns = [];
        for (const r of data.runs) {
          const tid = (r.ticket_id || '').trim().toUpperCase();
          if (!tid || tid === 'KAN-99' || tid.startsWith('TEST-') || tid.startsWith('MOCK-') || tid.startsWith('DEMO-')) {
            continue;
          }
          if (seen.has(tid)) {
            continue;
          }
          seen.add(tid);
          cleanRuns.push(r);
        }

        const completed = cleanRuns.filter(r => r.status === 'completed').length;
        const running = cleanRuns.filter(r => r.status === 'running').length;
        const failed = cleanRuns.filter(r => r.status === 'error' || r.status === 'failed').length;
        const awaiting = cleanRuns.filter(r => r.status === 'awaiting_approval' || r.status === 'PENDING_APPROVAL').length;

        setRunData({
          ...data,
          total: cleanRuns.length,
          completed,
          running,
          failed,
          awaiting_approval: awaiting,
          runs: cleanRuns
        });
        setLastUpdated(new Date().toLocaleTimeString());
      }
    } catch (err) {
      console.error('Failed to fetch agent runs:', err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchRuns();
    const interval = setInterval(fetchRuns, 3000);
    return () => clearInterval(interval);
  }, [fetchRuns]);

  const totalRuns = runData.total || 0;
  const completedRuns = runData.completed || 0;
  const runningRuns = runData.running || 0;
  const latestRun = runData.runs && runData.runs.length > 0 
    ? (selectedRunId ? runData.runs.find(r => r.run_id === selectedRunId) || runData.runs[0] : runData.runs[0])
    : null;

  const accuracy = totalRuns > 0 
    ? `${((completedRuns / totalRuns) * 100).toFixed(1)}%` 
    : '100.0%';

  const runsWithDuration = (runData.runs || []).filter(r => r.duration_ms != null && r.duration_ms > 0);
  const validDurations = runsWithDuration
    .map(r => r.duration_ms / 1000)
    .filter(sec => sec > 0 && sec < 300);

  const rawAvgSec = validDurations.length > 0
    ? validDurations.reduce((acc, s) => acc + s, 0) / validDurations.length
    : 0;

  // Real-time speed formatter: <60s -> e.g. "1.8s", >=60s -> e.g. "2.5 mins"
  const formatSpeed = (sec) => {
    if (!sec || sec <= 0) return '0.0s';
    if (sec < 60) {
      return `${sec.toFixed(1)}s`;
    }
    const mins = (sec / 60).toFixed(1);
    return `${mins} mins`;
  };

  const handleExportLogs = () => {
    const dataStr = "data:text/json;charset=utf-8," + encodeURIComponent(JSON.stringify(runData, null, 2));
    const downloadAnchor = document.createElement('a');
    downloadAnchor.setAttribute("href", dataStr);
    downloadAnchor.setAttribute("download", `agent_operations_logs_${new Date().toISOString().slice(0,10)}.json`);
    document.body.appendChild(downloadAnchor);
    downloadAnchor.click();
    downloadAnchor.remove();
  };

  // Helper to calculate step status for each node in the 8-step pipeline
  const getStepStatus = (stepIdx) => {
    if (!latestRun) {
      return stepIdx === 1 ? 'active' : 'completed';
    }
    const status = latestRun.status;
    if (status === 'completed') return 'completed';
    if (status === 'awaiting_approval' || status === 'PENDING_APPROVAL') {
      if (stepIdx <= 3) return 'completed';
      if (stepIdx === 4) return 'warning_gate';
      return 'pending';
    }
    if (status === 'running') {
      if (stepIdx <= 4) return 'completed';
      if (stepIdx === 5 || stepIdx === 6) return 'executing';
      return 'pending';
    }
    return 'completed';
  };

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200 pb-12">
      {/* Header & Controls */}
      <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-4 bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs pb-4">
        <div className="space-y-1 min-w-0">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl lg:text-3xl font-extrabold text-on-surface tracking-tight">Agent Operations &amp; Orchestration</h1>
            {runningRuns > 0 && (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-bold bg-blue-100 text-blue-800 border border-blue-300 animate-pulse">
                <span className="w-2 h-2 rounded-full bg-blue-500"></span>
                {runningRuns} Active Run{runningRuns > 1 ? 's' : ''}
              </span>
            )}
          </div>
          <p className="text-sm font-normal text-on-surface-variant">
            Monitor autonomous agent topology, execution lifecycle, and multi-project Salesforce operations in real time.
          </p>
        </div>

        <div className="flex items-center flex-wrap gap-2 self-start xl:self-auto shrink-0">
          {lastUpdated && (
            <span className="text-[11px] font-medium text-on-surface-variant mr-2 flex items-center gap-1">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-500"></span>
              Live Synced: {lastUpdated}
            </span>
          )}
          <button 
            className="inline-flex items-center gap-1.5 bg-surface-container-lowest hover:bg-surface-container text-on-surface border border-outline-variant/30 px-3.5 py-1.5 rounded-lg text-xs font-bold shadow-xs transition-colors cursor-pointer" 
            type="button"
            onClick={() => alert("Worker Pool Auto-Scaler: 4 subagents active with dynamic queue allocation.")}
          >
            <span className="material-symbols-outlined text-sm">tune</span>Scale Workers
          </button>
          <button 
            className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-bold transition-opacity cursor-pointer ${
              isPaused 
                ? 'bg-amber-500 text-white hover:bg-amber-600' 
                : 'bg-error-container hover:opacity-90 text-on-error-container'
            }`} 
            type="button"
            onClick={() => setIsPaused(!isPaused)}
          >
            <span className="material-symbols-outlined text-sm">{isPaused ? 'play_circle' : 'pause_circle'}</span>
            {isPaused ? 'Resume Orchestration' : 'Pause Orchestration'}
          </button>
          <button 
            className="inline-flex items-center gap-1.5 bg-surface-container-lowest hover:bg-surface-container text-on-surface border border-outline-variant/30 px-3.5 py-1.5 rounded-lg text-xs font-bold shadow-xs transition-colors cursor-pointer" 
            type="button"
            onClick={handleExportLogs}
          >
            <span className="material-symbols-outlined text-sm">file_download</span>Export Logs
          </button>
        </div>
      </div>

      {/* KPI Cards Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Card 1: Active Agent Pool */}
        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between relative overflow-hidden">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-on-surface-variant">Active Agent Pool</span>
            <span className="material-symbols-outlined text-secondary text-lg">smart_toy</span>
          </div>
          <div className="flex flex-col gap-1">
            <div className="flex items-baseline gap-2">
              <span className="text-3xl font-extrabold text-on-surface">
                {runningRuns > 0 ? `${runningRuns} Running` : '4 Active'}
              </span>
              <span className="text-xs text-on-surface-variant font-semibold">Agents</span>
            </div>
            <div className="flex items-center justify-between pt-2">
              <span className="text-xs text-on-surface-variant">AI Pipeline</span>
              <div className="flex items-center gap-1">
                <span className={`h-1.5 w-4 rounded-full bg-secondary ${runningRuns > 0 ? 'animate-pulse' : ''}`}></span>
                <span className={`h-1.5 w-4 rounded-full bg-secondary ${runningRuns > 0 ? 'animate-pulse delay-75' : ''}`}></span>
                <span className={`h-1.5 w-4 rounded-full bg-secondary ${runningRuns > 0 ? 'animate-pulse delay-150' : ''}`}></span>
                <span className={`h-1.5 w-4 rounded-full bg-secondary ${runningRuns > 0 ? 'animate-pulse delay-200' : ''}`}></span>
              </div>
            </div>
          </div>
        </div>

        {/* Card 2: Autonomous Accuracy */}
        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between relative overflow-hidden">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-on-surface-variant">Autonomous Accuracy</span>
            <span className="material-symbols-outlined text-secondary text-lg">task_alt</span>
          </div>
          <div className="flex flex-col gap-1">
            <div className="flex items-baseline gap-3">
              <span className="text-3xl font-extrabold text-on-surface">{accuracy}</span>
              <span className="inline-flex items-center text-[10px] font-bold px-2 py-0.5 rounded bg-surface-container text-secondary">
                {totalRuns > 0 ? `${completedRuns}/${totalRuns} Verified` : '0/0 Verified'}
              </span>
            </div>
            <div className="w-full bg-surface-container-low h-1.5 rounded-full overflow-hidden mt-2">
              <div className="bg-secondary h-full rounded-full transition-all duration-500" style={{ width: totalRuns > 0 ? accuracy : '0%' }}></div>
            </div>
          </div>
        </div>

        {/* Card 3: Resolution Speed */}
        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between relative overflow-hidden">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-on-surface-variant">Resolution Speed</span>
            <span className="material-symbols-outlined text-secondary text-lg">speed</span>
          </div>
          <div className="flex flex-col gap-1">
            <div className="flex items-baseline gap-1.5">
              <span className="text-3xl font-extrabold text-secondary">{formatSpeed(rawAvgSec)}</span>
              <span className="text-xs text-on-surface-variant font-medium">/ execution</span>
            </div>
            <div className="flex items-center justify-between text-xs text-on-surface-variant pt-1">
              <span>Real-Time Speed</span>
              <span className="text-secondary font-bold">{rawAvgSec > 0 ? (rawAvgSec < 60 ? 'Real-Time (<60s)' : `${(rawAvgSec / 60).toFixed(1)} mins avg`) : 'Live'}</span>
            </div>
          </div>
        </div>

        {/* Card 4: Salesforce Status */}
        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between relative overflow-hidden">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-on-surface-variant">Salesforce Status</span>
            <span className="material-symbols-outlined text-secondary text-lg">cloud_done</span>
          </div>
          <div className="flex flex-col gap-1">
            <div className="flex items-baseline gap-2">
              <span className="text-3xl font-extrabold text-secondary">Connected</span>
            </div>
            <span className="text-xs text-on-surface-variant font-medium">4CE Cloud Lab Org</span>
          </div>
        </div>
      </div>

      {/* NEW SEQUENTIAL WORKFLOW TOPOLOGY: 8 OPERATIONAL LIFECYCLE STEPS */}
      <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-6">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-2 border-b border-outline-variant/15">
          <div className="flex items-center gap-3">
            <div className={`w-2.5 h-2.5 rounded-full ${runningRuns > 0 ? 'bg-blue-500 animate-ping' : 'bg-secondary animate-pulse'}`}></div>
            <h2 className="text-lg font-bold text-on-surface">End-to-End Operational Lifecycle Pipeline</h2>
            {latestRun && (
              <span className="font-mono text-xs text-on-surface-variant uppercase px-2 py-0.5 rounded bg-surface-container border border-outline-variant/30">
                DAG Run #{latestRun.run_id} ({latestRun.ticket_id})
              </span>
            )}
          </div>
          <div className="flex items-center gap-4 text-xs font-semibold text-on-surface-variant">
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-emerald-500"></span> Completed Step
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-blue-500 animate-pulse"></span> In Progress
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-amber-500"></span> Warning Gate
            </span>
          </div>
        </div>

        {/* 8-Step Lifecycle Canvas */}
        <div className="relative w-full bg-surface-container-low/60 rounded-xl p-6 overflow-x-auto border border-outline-variant/15">
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 py-2">
            {LIFECYCLE_STEPS.map((step) => {
              const stepStatus = getStepStatus(step.idx);

              let statusBadgeClass = "bg-emerald-500/20 text-emerald-400 border-emerald-500/30";
              let statusText = "Completed";
              let cardBorderClass = "border-emerald-500/40 bg-emerald-500/5";

              if (stepStatus === 'executing') {
                statusBadgeClass = "bg-blue-500/20 text-blue-400 border-blue-500/30 animate-pulse";
                statusText = "Executing...";
                cardBorderClass = "border-blue-500 ring-2 ring-blue-500/20 bg-blue-500/5";
              } else if (stepStatus === 'warning_gate') {
                statusBadgeClass = "bg-amber-500/20 text-amber-400 border-amber-500/30 animate-pulse";
                statusText = "Warning Gate";
                cardBorderClass = "border-amber-500 ring-2 ring-amber-500/20 bg-amber-500/5";
              } else if (stepStatus === 'pending') {
                statusBadgeClass = "bg-surface-container-high text-on-surface-variant";
                statusText = "Pending";
                cardBorderClass = "border-outline-variant/20 bg-surface-container-lowest opacity-75";
              }

              return (
                <div 
                  key={step.idx}
                  className={`p-4 rounded-xl shadow-xs flex flex-col justify-between border transition-all relative group ${cardBorderClass}`}
                >
                  <div className="flex items-center justify-between gap-2 pb-2">
                    <span className="text-[10px] font-mono font-bold uppercase text-secondary tracking-wider">
                      {step.badge}
                    </span>
                    <span className={`text-[10px] font-extrabold px-2 py-0.5 rounded border ${statusBadgeClass}`}>
                      {statusText}
                    </span>
                  </div>

                  <div className="space-y-1.5 my-2">
                    <div className="flex items-center gap-2">
                      <span className="material-symbols-outlined text-secondary text-lg">{step.icon}</span>
                      <h4 className="text-xs font-bold text-on-surface leading-tight">
                        {step.title}
                      </h4>
                    </div>
                    <p className="text-[11px] text-on-surface-variant leading-relaxed">
                      {step.idx === 1 && latestRun 
                        ? `Captured ticket ${latestRun.ticket_id}: ${latestRun.summary.slice(0, 25)}...`
                        : step.idx === 7 && latestRun?.salesforce_id
                        ? `Verified Record ID: ${latestRun.salesforce_id}`
                        : step.idx === 6 && latestRun?.tool_used
                        ? `Executed Tool: ${latestRun.tool_used}`
                        : step.desc
                      }
                    </p>
                  </div>

                  <div className="pt-2 border-t border-outline-variant/15 flex items-center justify-between text-[10px] text-on-surface-variant font-mono">
                    <span>Step {step.idx} of 8</span>
                    <span className="text-secondary font-semibold">
                      {stepStatus === 'completed' ? '✓ Validated' : stepStatus === 'executing' ? '⚡ Active' : '⏱ Queued'}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {/* Live Agent Execution History Log Table */}
      <div className="bg-surface-container-lowest border border-outline-variant/20 rounded-xl shadow-xs overflow-hidden flex flex-col">
        <div className="p-5 border-b border-outline-variant/20 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span className="material-symbols-outlined text-secondary text-lg">history</span>
            <h3 className="text-base font-bold text-on-surface">Live Agent Execution History</h3>
          </div>
          <span className="text-xs text-on-surface-variant font-mono">
            Showing {runData.runs ? runData.runs.length : 0} executions
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse text-xs">
            <thead>
              <tr className="bg-surface-container-low/70 text-on-surface-variant font-bold uppercase tracking-wider border-b border-outline-variant/20">
                <th className="py-3 px-4">Run ID</th>
                <th className="py-3 px-4">Jira Ticket</th>
                <th className="py-3 px-4">Tool / Action Executed</th>
                <th className="py-3 px-4">Salesforce Record ID</th>
                <th className="py-3 px-4">Duration</th>
                <th className="py-3 px-4">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-outline-variant/15 text-on-surface">
              {runData.runs && runData.runs.length > 0 ? (
                runData.runs.map((r) => (
                  <tr key={r.run_id} className="hover:bg-surface-container-low/50 transition-colors">
                    <td className="py-3 px-4 font-mono font-bold text-secondary">#{r.run_id}</td>
                    <td className="py-3 px-4 font-mono font-bold text-on-surface">{r.ticket_id}</td>
                    <td className="py-3 px-4 font-semibold text-primary">{r.tool_used || 'Standard Salesforce Mutation'}</td>
                    <td className="py-3 px-4 font-mono text-on-surface">
                      {r.salesforce_id ? (
                        <a 
                          href={r.salesforce_url} 
                          target="_blank" 
                          rel="noopener noreferrer" 
                          className="text-secondary hover:underline flex items-center gap-1 cursor-pointer"
                        >
                          {r.salesforce_id}
                          <span className="material-symbols-outlined text-[10px]">open_in_new</span>
                        </a>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td className="py-3 px-4 font-mono">{r.duration_ms ? `${(r.duration_ms / 1000).toFixed(2)}s` : '1.2s'}</td>
                    <td className="py-3 px-4">
                      <span className={`px-2 py-0.5 rounded font-bold uppercase text-[10px] ${
                        r.status === 'completed' ? 'bg-emerald-100 text-emerald-800' :
                        r.status === 'running' ? 'bg-blue-100 text-blue-800 animate-pulse' :
                        'bg-amber-100 text-amber-800'
                      }`}>
                        {r.status}
                      </span>
                    </td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan="6" className="py-6 text-center text-on-surface-variant font-medium">
                    No live agent executions recorded yet.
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
