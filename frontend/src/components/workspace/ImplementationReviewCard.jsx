import React, { useState, useEffect } from 'react';
import { apiService } from '../../services/apiService';
import { formatErrorMessage } from '../../utils/notificationUtils';

export function ImplementationReviewCard({ ticketId, approvedPlan, onImplementationUpdated }) {
  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [authorizing, setAuthorizing] = useState(false);
  const [correcting, setCorrecting] = useState(false);
  const [isCorrectionModalOpen, setIsCorrectionModalOpen] = useState(false);
  const [correctionFeedback, setCorrectionFeedback] = useState('');
  const [errorMessage, setErrorMessage] = useState(null);
  const [activeTab, setActiveTab] = useState('diff'); // 'steps', 'diff', 'manifest', 'checks'
  const [selectedFileFilter, setSelectedFileFilter] = useState('ALL');
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (ticketId) {
      loadLatestSession();
    }
  }, [ticketId]);

  const loadLatestSession = async () => {
    setLoading(true);
    setErrorMessage(null);
    try {
      const res = await apiService.getLatestImplementationSession(ticketId);
      if (res && res.has_session !== false && res.session_id) {
        setSession(res);
      } else {
        setSession(null);
      }
    } catch (err) {
      console.debug("No implementation session found or implementation disabled:", err);
      setSession(null);
    } finally {
      setLoading(false);
    }
  };

  const handleAuthorize = async () => {
    if (!approvedPlan || !approvedPlan.metadata?.plan_id) return;
    setAuthorizing(true);
    setErrorMessage(null);
    try {
      const res = await apiService.authorizeCodeImplementation(
        ticketId,
        approvedPlan.metadata.plan_id,
        "Authorized implementation in isolated engineering workspace."
      );
      setSession(res);
      if (onImplementationUpdated) onImplementationUpdated(res);
    } catch (err) {
      setErrorMessage(formatErrorMessage(err, "Failed to authorize code implementation"));
    } finally {
      setAuthorizing(false);
    }
  };

  const handleStartImplementation = async () => {
    setExecuting(true);
    setErrorMessage(null);
    try {
      const res = await apiService.startCodeImplementation(
        ticketId,
        session?.session_id
      );
      setSession(res);
      if (onImplementationUpdated) onImplementationUpdated(res);
    } catch (err) {
      setErrorMessage(formatErrorMessage(err, "Failed to execute implementation"));
    } finally {
      setExecuting(false);
    }
  };

  const handleRequestCorrection = async () => {
    if (!correctionFeedback.trim() || !session?.session_id) return;
    setCorrecting(true);
    setErrorMessage(null);
    try {
      const res = await apiService.requestImplementationCorrection(
        ticketId,
        session.session_id,
        correctionFeedback.trim()
      );
      setSession(res);
      setIsCorrectionModalOpen(false);
      setCorrectionFeedback('');
      if (onImplementationUpdated) onImplementationUpdated(res);
    } catch (err) {
      setErrorMessage(formatErrorMessage(err, "Failed to submit correction feedback"));
    } finally {
      setCorrecting(false);
    }
  };

  const handleCancelSession = async () => {
    if (!session?.session_id) return;
    try {
      const res = await apiService.cancelImplementationSession(ticketId, session.session_id);
      loadLatestSession();
    } catch (err) {
      setErrorMessage(formatErrorMessage(err, "Failed to cancel implementation session"));
    }
  };

  const copyDiffToClipboard = () => {
    if (!session?.diff_content) return;
    navigator.clipboard.writeText(session.diff_content);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const getStatusBadge = (status) => {
    const s = String(status || '').toUpperCase();
    switch (s) {
      case 'AUTHORIZED':
        return {
          bg: 'bg-blue-500/10 text-blue-400 border-blue-500/30',
          dot: 'bg-blue-400',
          label: 'Authorized - Ready'
        };
      case 'INITIALIZING':
      case 'IMPLEMENTING':
        return {
          bg: 'bg-amber-500/10 text-amber-400 border-amber-500/30 animate-pulse',
          dot: 'bg-amber-400',
          label: 'Implementing in Workspace...'
        };
      case 'SELF_REVIEW':
      case 'VALIDATING':
        return {
          bg: 'bg-purple-500/10 text-purple-400 border-purple-500/30 animate-pulse',
          dot: 'bg-purple-400',
          label: 'Validating & Testing...'
        };
      case 'COMPLETED':
        return {
          bg: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30',
          dot: 'bg-emerald-400',
          label: 'Completed & Verified'
        };
      case 'COMPLETED_WITH_WARNINGS':
        return {
          bg: 'bg-amber-500/10 text-amber-300 border-amber-500/30',
          dot: 'bg-amber-400',
          label: 'Completed with Warnings'
        };
      case 'SCOPE_VIOLATION':
        return {
          bg: 'bg-rose-950/40 text-rose-300 border-rose-500/50',
          dot: 'bg-rose-500',
          label: 'Scope Violation Prevented'
        };
      case 'FAILED':
        return {
          bg: 'bg-red-500/10 text-red-400 border-red-500/30',
          dot: 'bg-red-400',
          label: 'Execution Failed'
        };
      case 'CANCELLED':
        return {
          bg: 'bg-slate-500/10 text-slate-400 border-slate-500/30',
          dot: 'bg-slate-400',
          label: 'Cancelled'
        };
      default:
        return {
          bg: 'bg-slate-500/10 text-slate-400 border-slate-500/30',
          dot: 'bg-slate-400',
          label: s || 'Not Started'
        };
    }
  };

  const isPlanApproved = approvedPlan && String(approvedPlan.metadata?.status).toUpperCase() === 'APPROVED';
  const hasActiveSession = !!session?.session_id;
  const statusBadge = getStatusBadge(session?.status);

  // If there's neither an approved plan nor an existing session, render prompt card
  if (!isPlanApproved && !hasActiveSession) {
    return (
      <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div className="flex items-center gap-3.5">
          <div className="h-10 w-10 rounded-xl bg-slate-800/80 border border-slate-700/50 text-slate-400 flex items-center justify-center shrink-0">
            <span className="material-symbols-outlined text-xl">terminal</span>
          </div>
          <div>
            <h4 className="text-sm font-semibold text-slate-200">Controlled AI Code Implementation (Phase 4C)</h4>
            <p className="text-xs text-slate-400">
              Requires an approved AI Engineering Plan before code modifications can be authorized in an isolated workspace.
            </p>
          </div>
        </div>
        <div className="shrink-0 flex items-center gap-2">
          <span className="text-xs text-slate-500 italic">Awaiting Plan Approval</span>
        </div>
      </div>
    );
  }

  // Filter diff lines by file if selected
  const renderDiffLines = () => {
    if (!session?.diff_content) {
      return (
        <div className="p-8 text-center text-slate-500 text-xs italic">
          No diff generated yet. Start implementation to generate code changes inside the workspace.
        </div>
      );
    }

    const lines = session.diff_content.split('\n');
    return (
      <div className="font-mono text-xs overflow-x-auto p-4 space-y-0.5 leading-5 select-text">
        {lines.map((line, idx) => {
          let lineClass = 'text-slate-300';
          let bgClass = '';
          if (line.startsWith('+++') || line.startsWith('---')) {
            lineClass = 'text-cyan-400 font-bold';
            bgClass = 'bg-cyan-950/20';
          } else if (line.startsWith('@@')) {
            lineClass = 'text-purple-400 font-semibold';
            bgClass = 'bg-purple-950/20 border-y border-purple-900/30 my-1 py-0.5';
          } else if (line.startsWith('+')) {
            lineClass = 'text-emerald-300';
            bgClass = 'bg-emerald-950/30 border-l-2 border-emerald-500 pl-2 -ml-2';
          } else if (line.startsWith('-')) {
            lineClass = 'text-rose-300';
            bgClass = 'bg-rose-950/30 border-l-2 border-rose-500 pl-2 -ml-2';
          }

          return (
            <div key={idx} className={`whitespace-pre px-1.5 rounded-xs ${lineClass} ${bgClass}`}>
              {line || ' '}
            </div>
          );
        })}
      </div>
    );
  };

  return (
    <div className="bg-slate-900/90 rounded-2xl border border-slate-800 shadow-md overflow-hidden">
      {/* Top Banner / Header */}
      <div className="p-5 border-b border-slate-800/80 bg-slate-950/40 flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div className="flex items-start sm:items-center gap-3.5 min-w-0">
          <div className="h-10 w-10 rounded-xl bg-indigo-500/10 border border-indigo-500/20 text-indigo-400 flex items-center justify-center shrink-0">
            <span className="material-symbols-outlined text-xl">precision_manufacturing</span>
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2.5 flex-wrap">
              <h3 className="text-base font-semibold text-slate-100">
                Controlled AI Code Implementation
              </h3>
              <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium border ${statusBadge.bg}`}>
                <span className={`h-1.5 w-1.5 rounded-full ${statusBadge.dot}`} />
                {statusBadge.label}
              </span>
            </div>
            <div className="flex items-center gap-3 text-xs text-slate-400 mt-0.5 flex-wrap">
              <span>Ticket: <strong className="text-slate-300 font-mono">{ticketId}</strong></span>
              {session?.plan_id && (
                <>
                  <span>•</span>
                  <span>Plan: <strong className="text-slate-300 font-mono">{session.plan_id} (v{session.plan_version})</strong></span>
                </>
              )}
              {session?.session_id && (
                <>
                  <span>•</span>
                  <span>Session: <strong className="text-slate-400 font-mono text-[11px]">{session.session_id}</strong></span>
                </>
              )}
            </div>
          </div>
        </div>

        {/* Action Controls */}
        <div className="flex items-center gap-2 flex-wrap shrink-0">
          {!hasActiveSession && isPlanApproved && (
            <button
              onClick={handleAuthorize}
              disabled={authorizing}
              className="px-3.5 py-1.5 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold shadow-xs flex items-center gap-1.5 disabled:opacity-50 transition-colors"
            >
              <span className="material-symbols-outlined text-base">verified_user</span>
              {authorizing ? 'Authorizing...' : 'Authorize Implementation'}
            </button>
          )}

          {hasActiveSession && session?.status === 'AUTHORIZED' && (
            <button
              onClick={handleStartImplementation}
              disabled={executing}
              className="px-3.5 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold shadow-xs flex items-center gap-1.5 disabled:opacity-50 transition-colors"
            >
              <span className="material-symbols-outlined text-base">play_arrow</span>
              {executing ? 'Executing...' : 'Start Implementation in Sandbox'}
            </button>
          )}

          {hasActiveSession && (session?.status === 'COMPLETED' || session?.status === 'COMPLETED_WITH_WARNINGS' || session?.status === 'FAILED') && (
            <>
              <button
                onClick={() => setIsCorrectionModalOpen(true)}
                className="px-3 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs font-medium flex items-center gap-1.5 transition-colors"
              >
                <span className="material-symbols-outlined text-base">edit_note</span>
                Request Correction
              </button>
              <button
                onClick={handleStartImplementation}
                disabled={executing}
                className="px-3 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs font-medium flex items-center gap-1.5 transition-colors"
                title="Re-run implementation in sandbox"
              >
                <span className="material-symbols-outlined text-base">replay</span>
                Re-run
              </button>
            </>
          )}

          {hasActiveSession && (session?.status === 'IMPLEMENTING' || session?.status === 'VALIDATING') && (
            <button
              onClick={handleCancelSession}
              className="px-3 py-1.5 rounded-xl bg-rose-950/40 hover:bg-rose-900/60 text-rose-300 border border-rose-800/40 text-xs font-medium flex items-center gap-1.5 transition-colors"
            >
              <span className="material-symbols-outlined text-base">cancel</span>
              Cancel
            </button>
          )}

          <button
            onClick={loadLatestSession}
            disabled={loading}
            className="p-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-400 hover:text-slate-200 transition-colors"
            title="Refresh session status"
          >
            <span className={`material-symbols-outlined text-base ${loading ? 'animate-spin' : ''}`}>refresh</span>
          </button>
        </div>
      </div>

      {/* Security Isolation Notice */}
      <div className="bg-slate-950/60 px-5 py-2.5 border-b border-slate-800/60 flex items-center justify-between text-xs text-slate-400 gap-3">
        <div className="flex items-center gap-2">
          <span className="material-symbols-outlined text-emerald-400 text-base">lock</span>
          <span>
            <strong>Isolated Engineering Workspace Guarantee:</strong> Modifications occur strictly inside a disposable sandbox. Zero remote Git pushes or Salesforce org deployments.
          </span>
        </div>
        {session?.metrics && (
          <div className="hidden sm:flex items-center gap-3 shrink-0 text-slate-400">
            <span>Duration: <strong className="text-slate-200">{session.metrics.total_duration_ms}ms</strong></span>
            <span>Files: <strong className="text-slate-200">{session.metrics.files_modified}</strong></span>
            <span>Lines: <strong className="text-emerald-400">+{session.metrics.total_lines_added}</strong> / <strong className="text-rose-400">-{session.metrics.total_lines_removed}</strong></span>
          </div>
        )}
      </div>

      {/* Error Banner */}
      {errorMessage && (
        <div className="m-4 p-3 bg-red-950/50 border border-red-500/40 rounded-xl text-xs text-red-200 flex items-start gap-2.5">
          <span className="material-symbols-outlined text-red-400 text-base shrink-0">error</span>
          <div className="flex-1">{errorMessage}</div>
          <button onClick={() => setErrorMessage(null)} className="text-red-400 hover:text-red-300">
            <span className="material-symbols-outlined text-base">close</span>
          </button>
        </div>
      )}

      {/* Navigation Tabs */}
      <div className="px-5 border-b border-slate-800 flex gap-2 overflow-x-auto bg-slate-950/20">
        <button
          onClick={() => setActiveTab('diff')}
          className={`py-3 px-3 text-xs font-medium border-b-2 transition-colors flex items-center gap-1.5 whitespace-nowrap ${
            activeTab === 'diff'
              ? 'border-indigo-400 text-indigo-300 font-semibold'
              : 'border-transparent text-slate-400 hover:text-slate-200'
          }`}
        >
          <span className="material-symbols-outlined text-base">difference</span>
          Unified Diff
          {session?.metrics?.diff_bytes > 0 && (
            <span className="px-1.5 py-0.2 rounded-full bg-slate-800 text-[10px] text-slate-300 font-mono">
              {session.metrics.diff_bytes}B
            </span>
          )}
        </button>

        <button
          onClick={() => setActiveTab('steps')}
          className={`py-3 px-3 text-xs font-medium border-b-2 transition-colors flex items-center gap-1.5 whitespace-nowrap ${
            activeTab === 'steps'
              ? 'border-indigo-400 text-indigo-300 font-semibold'
              : 'border-transparent text-slate-400 hover:text-slate-200'
          }`}
        >
          <span className="material-symbols-outlined text-base">format_list_numbered</span>
          Execution Steps
          {session?.steps?.length > 0 && (
            <span className="px-1.5 py-0.2 rounded-full bg-slate-800 text-[10px] text-slate-300">
              {session.steps.length}
            </span>
          )}
        </button>

        <button
          onClick={() => setActiveTab('manifest')}
          className={`py-3 px-3 text-xs font-medium border-b-2 transition-colors flex items-center gap-1.5 whitespace-nowrap ${
            activeTab === 'manifest'
              ? 'border-indigo-400 text-indigo-300 font-semibold'
              : 'border-transparent text-slate-400 hover:text-slate-200'
          }`}
        >
          <span className="material-symbols-outlined text-base">folder_open</span>
          File Change Manifest
          {session?.manifest?.length > 0 && (
            <span className="px-1.5 py-0.2 rounded-full bg-slate-800 text-[10px] text-slate-300">
              {session.manifest.length}
            </span>
          )}
        </button>

        <button
          onClick={() => setActiveTab('checks')}
          className={`py-3 px-3 text-xs font-medium border-b-2 transition-colors flex items-center gap-1.5 whitespace-nowrap ${
            activeTab === 'checks'
              ? 'border-indigo-400 text-indigo-300 font-semibold'
              : 'border-transparent text-slate-400 hover:text-slate-200'
          }`}
        >
          <span className="material-symbols-outlined text-base">verified</span>
          Safety & Validation Checks
          {session?.validation_checks?.length > 0 && (
            <span className={`px-1.5 py-0.2 rounded-full text-[10px] ${
              session.validation_checks.every(c => c.status === 'PASSED')
                ? 'bg-emerald-950 text-emerald-400'
                : 'bg-amber-950 text-amber-300'
            }`}>
              {session.validation_checks.filter(c => c.status === 'PASSED').length}/{session.validation_checks.length}
            </span>
          )}
        </button>
      </div>

      {/* Tab Contents */}
      <div className="p-5">
        {/* Tab 1: Unified Diff */}
        {activeTab === 'diff' && (
          <div className="space-y-3">
            <div className="flex items-center justify-between text-xs text-slate-400 flex-wrap gap-2">
              <span className="flex items-center gap-1.5">
                <span className="material-symbols-outlined text-sm text-indigo-400">code</span>
                Real Git unified diff generated against baseline workspace snapshot:
              </span>
              {session?.diff_content && (
                <button
                  onClick={copyDiffToClipboard}
                  className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs flex items-center gap-1.5 transition-colors"
                >
                  <span className="material-symbols-outlined text-sm">
                    {copied ? 'check' : 'content_copy'}
                  </span>
                  {copied ? 'Copied Diff!' : 'Copy Diff'}
                </button>
              )}
            </div>
            <div className="bg-slate-950 rounded-xl border border-slate-800 max-h-[460px] overflow-y-auto">
              {renderDiffLines()}
            </div>
          </div>
        )}

        {/* Tab 2: Execution Steps */}
        {activeTab === 'steps' && (
          <div className="space-y-3">
            {(!session?.steps || session.steps.length === 0) ? (
              <div className="p-8 text-center text-slate-500 text-xs italic">
                No steps executed yet. Trigger implementation to run the plan sequentially.
              </div>
            ) : (
              <div className="divide-y divide-slate-800/60 border border-slate-800 rounded-xl overflow-hidden bg-slate-950/40">
                {session.steps.map((step, idx) => (
                  <div key={idx} className="p-4 hover:bg-slate-900/40 transition-colors">
                    <div className="flex items-center justify-between gap-3">
                      <div className="flex items-center gap-2.5">
                        <span className="h-6 w-6 rounded-full bg-slate-800 text-slate-300 font-mono text-xs flex items-center justify-center font-bold">
                          {step.step_number}
                        </span>
                        <h5 className="text-sm font-medium text-slate-200">{step.title}</h5>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="text-[11px] text-slate-500 font-mono">{step.duration_ms}ms</span>
                        <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                          step.status === 'SUCCESS'
                            ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/30'
                            : 'bg-rose-500/10 text-rose-400 border border-rose-500/30'
                        }`}>
                          {step.status}
                        </span>
                      </div>
                    </div>
                    {step.explanation && (
                      <p className="text-xs text-slate-400 mt-1 pl-8.5">{step.explanation}</p>
                    )}
                    <div className="mt-2 pl-8.5 text-xs text-slate-400 space-y-1">
                      <div>Action: <span className="text-slate-300 font-mono text-[11px]">{step.action_taken}</span></div>
                      {step.target_files?.length > 0 && (
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="text-slate-500">Target Files:</span>
                          {step.target_files.map((tf, i) => (
                            <span key={i} className="px-1.5 py-0.5 rounded-sm bg-slate-800/80 text-cyan-300 font-mono text-[11px]">
                              {tf}
                            </span>
                          ))}
                        </div>
                      )}
                      {step.stderr && (
                        <div className="mt-1 p-2 rounded-lg bg-rose-950/40 border border-rose-900/50 text-rose-300 font-mono text-[11px]">
                          {step.stderr}
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Tab 3: File Change Manifest */}
        {activeTab === 'manifest' && (
          <div className="space-y-3">
            {(!session?.manifest || session.manifest.length === 0) ? (
              <div className="p-8 text-center text-slate-500 text-xs italic">
                No files modified yet.
              </div>
            ) : (
              <div className="border border-slate-800 rounded-xl overflow-hidden bg-slate-950/40">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-900/80 text-slate-400 font-semibold uppercase text-[10px] tracking-wider border-b border-slate-800">
                    <tr>
                      <th className="py-2.5 px-4">File Path</th>
                      <th className="py-2.5 px-3">Operation</th>
                      <th className="py-2.5 px-3">Lines (+/-)</th>
                      <th className="py-2.5 px-3">Baseline SHA</th>
                      <th className="py-2.5 px-3">Final SHA</th>
                      <th className="py-2.5 px-3">Scope Boundary</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60 font-mono text-[11px]">
                    {session.manifest.map((item, idx) => (
                      <tr key={idx} className="hover:bg-slate-900/40 transition-colors">
                        <td className="py-2.5 px-4 text-slate-200 font-medium">{item.file_path}</td>
                        <td className="py-2.5 px-3">
                          <span className="px-1.5 py-0.5 rounded-sm bg-slate-800 text-slate-300">
                            {item.action}
                          </span>
                        </td>
                        <td className="py-2.5 px-3">
                          <span className="text-emerald-400">+{item.lines_added}</span> / <span className="text-rose-400">-{item.lines_removed}</span>
                        </td>
                        <td className="py-2.5 px-3 text-slate-500">
                          {item.baseline_sha256 ? item.baseline_sha256.substring(0, 8) : 'NEW'}
                        </td>
                        <td className="py-2.5 px-3 text-slate-400">
                          {item.final_sha256 ? item.final_sha256.substring(0, 8) : 'DELETED'}
                        </td>
                        <td className="py-2.5 px-3">
                          {item.is_within_plan_scope ? (
                            <span className="inline-flex items-center gap-1 text-emerald-400 text-[10px]">
                              <span className="material-symbols-outlined text-xs">check_circle</span>
                              Approved
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 text-rose-400 text-[10px]">
                              <span className="material-symbols-outlined text-xs">warning</span>
                              Unapproved
                            </span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {/* Tab 4: Safety & Validation Checks */}
        {activeTab === 'checks' && (
          <div className="space-y-3">
            {(!session?.validation_checks || session.validation_checks.length === 0) ? (
              <div className="p-8 text-center text-slate-500 text-xs italic">
                No validation checks recorded yet. Validation runs automatically after implementation steps complete.
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {session.validation_checks.map((chk, idx) => {
                  const isPassed = chk.status === 'PASSED';
                  const isWarning = chk.status === 'WARNING';
                  return (
                    <div
                      key={idx}
                      className={`p-4 rounded-xl border transition-all ${
                        isPassed
                          ? 'bg-emerald-950/10 border-emerald-900/30'
                          : isWarning
                          ? 'bg-amber-950/10 border-amber-900/30'
                          : 'bg-rose-950/20 border-rose-900/40'
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className={`material-symbols-outlined text-base ${
                            isPassed ? 'text-emerald-400' : isWarning ? 'text-amber-400' : 'text-rose-400'
                          }`}>
                            {isPassed ? 'verified' : isWarning ? 'warning' : 'dangerous'}
                          </span>
                          <h6 className="text-xs font-semibold text-slate-200">{chk.name}</h6>
                        </div>
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium border ${
                          isPassed
                            ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30'
                            : isWarning
                            ? 'bg-amber-500/10 text-amber-300 border-amber-500/30'
                            : 'bg-rose-500/10 text-rose-400 border-rose-500/30'
                        }`}>
                          {chk.status}
                        </span>
                      </div>
                      <p className="text-xs text-slate-400 mt-2 line-clamp-3">{chk.details}</p>
                      <div className="mt-2.5 pt-2 border-t border-slate-800/60 flex items-center justify-between text-[11px] text-slate-500 font-mono">
                        <span>Target: {chk.target}</span>
                        {chk.duration_ms > 0 && <span>{chk.duration_ms}ms</span>}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Correction Request Modal */}
      {isCorrectionModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/70 backdrop-blur-xs">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 max-w-lg w-full shadow-2xl space-y-4">
            <div className="flex items-center justify-between">
              <h4 className="text-base font-semibold text-slate-100 flex items-center gap-2">
                <span className="material-symbols-outlined text-amber-400">edit_note</span>
                Request Implementation Correction
              </h4>
              <button
                onClick={() => setIsCorrectionModalOpen(false)}
                className="text-slate-400 hover:text-slate-200"
              >
                <span className="material-symbols-outlined">close</span>
              </button>
            </div>
            <p className="text-xs text-slate-400 leading-relaxed">
              Provide specific technical instructions or corrections. The agent will re-execute the implementation targeting your feedback within the approved plan boundary.
            </p>
            <textarea
              rows={4}
              value={correctionFeedback}
              onChange={(e) => setCorrectionFeedback(e.target.value)}
              placeholder="e.g. Ensure null check handles empty collections properly before loop iteration..."
              className="w-full rounded-xl bg-slate-950 border border-slate-800 p-3 text-xs text-slate-200 placeholder-slate-600 focus:outline-hidden focus:border-indigo-500 font-mono resize-none"
            />
            <div className="flex justify-end gap-2.5 pt-2">
              <button
                onClick={() => setIsCorrectionModalOpen(false)}
                className="px-3.5 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={handleRequestCorrection}
                disabled={correcting || !correctionFeedback.trim()}
                className="px-4 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold disabled:opacity-50 transition-colors flex items-center gap-1.5"
              >
                {correcting ? 'Submitting...' : 'Apply Correction'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
