import React, { useState, useEffect, useMemo } from 'react';
import { normaliseManualGuide } from '../../utils/guidanceUtils';

export function ResolutionGuidanceCard({
  guidance,
  ticket,
  loading,
  onClose,
  onExecuteAgent,
  onOpenPasswordModal,
  onRetry,
  isExecuting = false
}) {
  const [completedSteps, setCompletedSteps] = useState({});
  const [showSimilarModal, setShowSimilarModal] = useState(false);
  const [feedbackGiven, setFeedbackGiven] = useState(null); // 'yes' | 'no' | null
  const [showEvidence, setShowEvidence] = useState(false);

  const isCodeEngineering = useMemo(() => {
    if (!ticket) return false;
    if (
      ticket.cluster === 6 ||
      ['repo_software_bug_fix', 'repo_feature_development', 'salesforce_app_diagnostics'].includes(ticket.subtype)
    ) {
      return true;
    }
    const fullText = `${ticket.title || ''} ${ticket.summary || ''} ${ticket.description || ''}`.toLowerCase();
    return (
      fullText.includes('github') ||
      fullText.includes('repository') ||
      fullText.includes('git repo') ||
      fullText.includes('pull request') ||
      fullText.includes('lwc') ||
      fullText.includes('lightning web component') ||
      fullText.includes('apex')
    );
  }, [ticket]);

  // Check if current ticket is password reset / account unlock
  const isPasswordReset = useMemo(() => {
    if (!ticket || isCodeEngineering) return false;
    if (['password_reset', 'user_password_reset', 'account_unlock'].includes(ticket.subtype)) {
      return true;
    }
    const titleSummary = `${ticket.title || ''} ${ticket.summary || ''}`.toLowerCase();
    const fullText = `${titleSummary} ${ticket.description || ''}`.toLowerCase();
    const hasPasswordKeyword = /\b(password|pwd)\b/.test(titleSummary) || /\b(password|pwd)\b/.test(fullText);
    const hasResetUnlockIntent =
      /\b(reset|unlock|forgot|locked\s*out)\b/.test(titleSummary) ||
      (/\b(reset|unlock)\b/.test(fullText) && /\b(password|pwd|account|user)\b/.test(fullText));
    return (hasPasswordKeyword && hasResetUnlockIntent) || /\bunlock\s+(user|account)\b/.test(titleSummary);
  }, [ticket]);

  // Normalise API response into Human Manual format
  const data = useMemo(() => {
    return normaliseManualGuide(guidance, ticket);
  }, [guidance, ticket]);

  const ticketKey = ticket?.id || ticket?.key || 'default';

  // Load completed step state from localStorage per ticket
  useEffect(() => {
    if (!ticketKey) return;
    try {
      const saved = localStorage.getItem(`cms_manual_steps_${ticketKey}`);
      if (saved) {
        setCompletedSteps(JSON.parse(saved));
      } else {
        setCompletedSteps({});
      }
    } catch (e) {
      console.warn("Failed to read manual steps from localStorage:", e);
      setCompletedSteps({});
    }
  }, [ticketKey]);

  // Toggle step checkbox and persist
  const toggleStep = (stepId) => {
    setCompletedSteps(prev => {
      const next = { ...prev, [stepId]: !prev[stepId] };
      try {
        localStorage.setItem(`cms_manual_steps_${ticketKey}`, JSON.stringify(next));
      } catch (e) {
        console.warn("Failed to write manual steps to localStorage:", e);
      }
      return next;
    });
  };

  if (loading) {
    return (
      <div className="bg-white p-6 sm:p-7 rounded-2xl border border-gray-200/90 shadow-xs animate-pulse space-y-5">
        <div className="h-6 w-44 bg-gray-200 rounded"></div>
        <div className="h-4 w-80 bg-gray-100 rounded"></div>
        <div className="h-16 bg-amber-50/80 rounded-lg"></div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6 pt-2">
          <div className="space-y-2">
            <div className="h-3 w-20 bg-gray-200 rounded"></div>
            <div className="h-10 bg-gray-100 rounded"></div>
          </div>
          <div className="space-y-2">
            <div className="h-3 w-20 bg-gray-200 rounded"></div>
            <div className="h-10 bg-gray-100 rounded"></div>
          </div>
        </div>
        <div className="space-y-3 pt-2">
          <div className="h-4 w-28 bg-gray-200 rounded"></div>
          <div className="h-14 bg-gray-100 rounded-lg"></div>
          <div className="h-14 bg-gray-100 rounded-lg"></div>
        </div>
      </div>
    );
  }

  if (!data) return null;

  return (
    <div className="bg-white rounded-2xl border border-gray-200/90 shadow-xs p-6 sm:p-7 space-y-6 text-gray-900 transition-all">
      {/* 1. Title & Provenance Subtitle */}
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-gray-900 tracking-tight">
            {data.title}
          </h2>
          <p className="text-xs text-gray-500 font-normal leading-relaxed mt-1">
            {data.subtitle}
          </p>
        </div>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            className="text-xs text-gray-400 hover:text-gray-700 font-semibold cursor-pointer shrink-0 pt-1 flex items-center gap-1 transition-colors"
            title="Hide Solution Guide"
          >
            <span>Hide</span>
            <span>✕</span>
          </button>
        )}
      </div>

      {/* 2. Yellow Callout Note */}
      <div className="border-l-4 border-amber-400 bg-amber-50/90 p-4 rounded-r-lg text-xs md:text-sm text-gray-800 leading-relaxed font-medium">
        {data.calloutNote}
      </div>

      {/* 3. Before you start (2 Columns: You need / Have ready) */}
      <div className="space-y-3">
        <h3 className="text-sm font-bold text-gray-900">
          Before you start
        </h3>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6 pt-1 pb-4 border-b border-gray-100">
          {/* Column 1: You need */}
          <div>
            <span className="text-xs text-gray-400 font-normal block mb-1">
              You need
            </span>
            <p className="text-xs md:text-sm text-gray-800 leading-relaxed font-normal">
              {data.beforeYouStart.accessNeeded}. If you do not have it, ask {data.beforeYouStart.askIfMissing}.
            </p>
          </div>

          {/* Column 2: Have ready */}
          <div>
            <span className="text-xs text-gray-400 font-normal block mb-1">
              Have ready
            </span>
            {data.beforeYouStart.haveReady.length > 0 ? (
              <div className="space-y-1">
                {data.beforeYouStart.haveReady.map((item, idx) => (
                  <p key={idx} className="text-xs md:text-sm text-gray-800 leading-relaxed">
                    <span className="text-gray-600 font-normal">{item.label}: </span>
                    <span className="font-bold text-gray-900">{item.value}</span>
                  </p>
                ))}
              </div>
            ) : (
              <p className="text-xs md:text-sm text-gray-800 leading-relaxed">
                The details in this ticket and standard Salesforce access.
              </p>
            )}
          </div>
        </div>
      </div>

      {/* 3.5 Apex Diagnosis Engine Intelligence (Phase 2) */}
      {guidance?.apex_diagnosis?.primary_hypothesis && (
        <div className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-indigo-100 pb-3">
            <div className="flex items-center gap-2">
              <span className="material-symbols-outlined text-indigo-600 text-lg">psychology</span>
              <h3 className="text-sm font-bold text-indigo-950">
                Apex Code Intelligence &amp; Root-Cause Diagnosis
              </h3>
            </div>
            <div className="flex items-center gap-2">
              {guidance.apex_diagnosis.primary_hypothesis.runtime_verification_status && (
                <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider ${
                  guidance.apex_diagnosis.primary_hypothesis.runtime_verification_status === 'runtime_confirmed'
                    ? 'bg-emerald-600 text-white shadow-2xs'
                    : guidance.apex_diagnosis.primary_hypothesis.runtime_verification_status === 'runtime_supported'
                    ? 'bg-blue-600 text-white shadow-2xs'
                    : guidance.apex_diagnosis.primary_hypothesis.runtime_verification_status.startsWith('simulated')
                    ? 'bg-purple-600 text-white shadow-2xs'
                    : guidance.apex_diagnosis.primary_hypothesis.runtime_verification_status === 'runtime_contradicted'
                    ? 'bg-rose-600 text-white shadow-2xs'
                    : 'bg-slate-200 text-slate-700'
                }`}>
                  {guidance.apex_diagnosis.primary_hypothesis.runtime_verification_status.replace(/_/g, ' ')}
                </span>
              )}
              <span className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold uppercase tracking-wider ${
                guidance.apex_diagnosis.primary_hypothesis.confidence === 'high' 
                  ? 'bg-emerald-100 text-emerald-800 border border-emerald-300' 
                  : guidance.apex_diagnosis.primary_hypothesis.confidence === 'medium'
                  ? 'bg-blue-100 text-blue-800 border border-blue-300'
                  : 'bg-amber-100 text-amber-800 border border-amber-300'
              }`}>
                {guidance.apex_diagnosis.primary_hypothesis.confidence} Confidence
              </span>
              <span className="px-2 py-0.5 rounded bg-indigo-100 text-indigo-700 text-[10px] font-mono font-semibold">
                {guidance.apex_diagnosis.primary_hypothesis.category}
              </span>
            </div>
          </div>

          {/* Phase 3.1: Explicit Simulated Mock Data Banner */}
          {(guidance.apex_diagnosis.is_mock || guidance.apex_diagnosis.runtime_analysis?.is_mock) && (
            <div className="p-2.5 bg-amber-500/10 border border-amber-500/30 rounded-lg flex items-center justify-between text-xs text-amber-900 font-semibold">
              <div className="flex items-center gap-2">
                <span className="material-symbols-outlined text-amber-600 text-sm">science</span>
                <span>SIMULATED DATA | NOT FROM A REAL SALESFORCE ORG</span>
              </div>
              <span className="text-[10px] bg-amber-200/60 text-amber-900 px-2 py-0.5 rounded uppercase font-bold tracking-wider">
                Synthetic Mock
              </span>
            </div>
          )}

          {/* Phase 3.1: Log Truncation or Partial Metrics Warning */}
          {guidance.apex_diagnosis.runtime_analysis?.is_truncated && (
            <div className="p-2 bg-yellow-50 border border-yellow-200 rounded text-[11px] text-yellow-800 flex items-center gap-1.5">
              <span className="material-symbols-outlined text-xs text-yellow-600">warning</span>
              <span>Truncated Log: Execution exceeded event/byte limits. Cumulative governor telemetry may be incomplete.</span>
            </div>
          )}

          {/* Phase 3: Confidence Comparison Callout */}
          {guidance.apex_diagnosis.confidence_comparison && (
            <div className="p-3 bg-white rounded-lg border border-indigo-200 shadow-2xs text-xs space-y-1">
              <div className="flex items-center gap-2 text-indigo-950 font-bold">
                <span className="material-symbols-outlined text-sm text-indigo-600">compare_arrows</span>
                <span>Runtime Evidence Confidence Adjustment:</span>
                <span className="line-through text-slate-400 uppercase text-[10px]">
                  {guidance.apex_diagnosis.confidence_comparison.before_confidence}
                </span>
                <span>→</span>
                <span className="text-emerald-700 font-extrabold uppercase text-[10px]">
                  {guidance.apex_diagnosis.confidence_comparison.after_confidence}
                </span>
              </div>
              <p className="text-slate-600 text-[11px] leading-relaxed">
                {guidance.apex_diagnosis.confidence_comparison.change_reason}
              </p>
            </div>
          )}

          {/* Phase 3: Governor Limit Telemetry Snapshot */}
          {guidance.apex_diagnosis.runtime_analysis?.governor_limits && (
            <div className="space-y-2 pt-1">
              <div className="flex items-center justify-between text-xs">
                <div className="flex items-center gap-1.5 font-bold text-indigo-950">
                  <span className="material-symbols-outlined text-sm text-indigo-600">speed</span>
                  <span>Salesforce Governor Limit Telemetry</span>
                  <span className="text-[10px] px-1.5 py-0.2 rounded bg-indigo-100 text-indigo-700 font-mono">
                    {guidance.apex_diagnosis.runtime_analysis.governor_limits.execution_context || 'synchronous'}
                  </span>
                </div>
                {guidance.apex_diagnosis.debug_logs_analyzed?.[0] && (
                  <span className="font-mono text-[10px] text-slate-500">
                    Log: {guidance.apex_diagnosis.debug_logs_analyzed[0].id} ({guidance.apex_diagnosis.debug_logs_analyzed[0].duration_ms || 0}ms)
                  </span>
                )}
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <div className={`p-2.5 rounded-lg border text-center ${
                  guidance.apex_diagnosis.runtime_analysis.governor_limits.soql_queries >= guidance.apex_diagnosis.runtime_analysis.governor_limits.soql_queries_limit
                    ? 'bg-rose-50 border-rose-300 text-rose-900'
                    : 'bg-white border-indigo-100 text-slate-800'
                }`}>
                  <span className="text-[10px] uppercase font-semibold text-slate-500 block">SOQL Queries</span>
                  <span className="font-mono font-bold text-xs">
                    {guidance.apex_diagnosis.runtime_analysis.governor_limits.soql_queries} / {guidance.apex_diagnosis.runtime_analysis.governor_limits.soql_queries_limit}
                  </span>
                </div>
                <div className={`p-2.5 rounded-lg border text-center ${
                  guidance.apex_diagnosis.runtime_analysis.governor_limits.dml_statements >= guidance.apex_diagnosis.runtime_analysis.governor_limits.dml_statements_limit
                    ? 'bg-rose-50 border-rose-300 text-rose-900'
                    : 'bg-white border-indigo-100 text-slate-800'
                }`}>
                  <span className="text-[10px] uppercase font-semibold text-slate-500 block">DML Statements</span>
                  <span className="font-mono font-bold text-xs">
                    {guidance.apex_diagnosis.runtime_analysis.governor_limits.dml_statements} / {guidance.apex_diagnosis.runtime_analysis.governor_limits.dml_statements_limit}
                  </span>
                </div>
                <div className={`p-2.5 rounded-lg border text-center ${
                  guidance.apex_diagnosis.runtime_analysis.governor_limits.cpu_time_ms >= guidance.apex_diagnosis.runtime_analysis.governor_limits.cpu_time_limit_ms
                    ? 'bg-rose-50 border-rose-300 text-rose-900'
                    : 'bg-white border-indigo-100 text-slate-800'
                }`}>
                  <span className="text-[10px] uppercase font-semibold text-slate-500 block">CPU Time</span>
                  <span className="font-mono font-bold text-xs">
                    {guidance.apex_diagnosis.runtime_analysis.governor_limits.cpu_time_ms}ms / {guidance.apex_diagnosis.runtime_analysis.governor_limits.cpu_time_limit_ms}ms
                  </span>
                </div>
                <div className={`p-2.5 rounded-lg border text-center ${
                  guidance.apex_diagnosis.runtime_analysis.governor_limits.heap_bytes >= guidance.apex_diagnosis.runtime_analysis.governor_limits.heap_limit_bytes
                    ? 'bg-rose-50 border-rose-300 text-rose-900'
                    : 'bg-white border-indigo-100 text-slate-800'
                }`}>
                  <span className="text-[10px] uppercase font-semibold text-slate-500 block">Heap Size</span>
                  <span className="font-mono font-bold text-xs">
                    {Math.round(guidance.apex_diagnosis.runtime_analysis.governor_limits.heap_bytes / 1024)}KB / {Math.round(guidance.apex_diagnosis.runtime_analysis.governor_limits.heap_limit_bytes / 1024)}KB
                  </span>
                </div>
              </div>
            </div>
          )}

          <div className="space-y-2">
            <h4 className="text-sm font-extrabold text-indigo-950">
              {guidance.apex_diagnosis.primary_hypothesis.title}
            </h4>
            <p className="text-xs text-indigo-900 leading-relaxed font-medium">
              {guidance.apex_diagnosis.primary_hypothesis.description}
            </p>
          </div>

          {/* Affected Components */}
          {guidance.apex_diagnosis.affected_components?.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              <span className="text-[11px] font-bold text-indigo-900">Affected Symbols:</span>
              {guidance.apex_diagnosis.affected_components.map((comp, idx) => (
                <span key={idx} className="px-2 py-0.5 rounded bg-white border border-indigo-200 font-mono text-[10px] text-indigo-800 font-bold">
                  {comp}
                </span>
              ))}
            </div>
          )}

          {/* Missing Evidence / Unknowns */}
          {guidance.apex_diagnosis.primary_hypothesis.missing_evidence?.length > 0 && (
            <div className="p-3 bg-amber-50/80 rounded-lg border border-amber-200 text-xs space-y-1">
              <span className="font-bold text-amber-900 flex items-center gap-1">
                <span className="material-symbols-outlined text-sm">help_outline</span>
                Missing Runtime Evidence (Unverified):
              </span>
              <ul className="list-disc pl-4 text-amber-800 space-y-0.5 text-[11px]">
                {guidance.apex_diagnosis.primary_hypothesis.missing_evidence.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Correlated Evidence Drawer */}
          {guidance.apex_diagnosis.evidence?.length > 0 && (
            <div className="pt-2">
              <button
                type="button"
                onClick={() => setShowEvidence(prev => !prev)}
                className="text-xs font-bold text-indigo-700 hover:text-indigo-900 flex items-center gap-1 cursor-pointer"
              >
                <span>{showEvidence ? '▼ Hide' : '▶ Show'} Correlated Source Evidence ({guidance.apex_diagnosis.evidence.length} items)</span>
              </button>

              {showEvidence && (
                <div className="space-y-2.5 mt-3 pt-3 border-t border-indigo-100">
                  {guidance.apex_diagnosis.evidence.map((ev, idx) => (
                    <div key={idx} className="p-3 bg-white rounded-lg border border-indigo-100 shadow-2xs text-xs space-y-1">
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-[10px] font-bold text-indigo-600 bg-indigo-50 px-1.5 py-0.5 rounded">
                          {ev.evidence_id} • {ev.evidence_type}
                        </span>
                        <span className={`text-[10px] font-semibold ${ev.verified ? 'text-emerald-700' : 'text-slate-500'}`}>
                          {ev.verified ? '✓ Verified in Source' : 'Reported in Ticket'}
                        </span>
                      </div>
                      <p className="text-gray-800 font-medium">{ev.description}</p>
                      {ev.file_path && (
                        <p className="text-[11px] font-mono text-slate-500">
                          File: {ev.file_path}{ev.line_number ? ` (line ${ev.line_number})` : ''}
                        </p>
                      )}
                      {ev.snippet && (
                        <pre className="p-2 bg-slate-900 text-emerald-400 font-mono text-[10px] rounded overflow-x-auto whitespace-pre-wrap mt-1">
                          {ev.snippet}
                        </pre>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Manual Remediation Code Samples */}
          {guidance.apex_diagnosis.recommended_resolution?.length > 0 && (
            <div className="pt-2 space-y-3">
              <h4 className="text-xs font-bold text-indigo-950 uppercase tracking-wider flex items-center gap-1">
                <span className="material-symbols-outlined text-sm text-indigo-600">code</span>
                Recommended Manual Remediation Pattern (Developer Reference)
              </h4>
              {guidance.apex_diagnosis.recommended_resolution.map((step, idx) => (
                <div key={idx} className="p-3.5 bg-white rounded-lg border border-indigo-200 text-xs space-y-2">
                  <div className="font-bold text-gray-900 flex items-center justify-between">
                    <span>{step.step}. {step.title}</span>
                    <span className="text-[10px] font-mono text-slate-500">{step.target_file_or_component}</span>
                  </div>
                  <p className="text-gray-700 leading-relaxed">{step.description}</p>
                  {step.code_snippet_sample && (
                    <pre className="p-2.5 bg-slate-900 text-emerald-300 font-mono text-[11px] rounded-lg overflow-x-auto whitespace-pre-wrap leading-relaxed border border-slate-800">
                      {step.code_snippet_sample}
                    </pre>
                  )}
                  {step.verification_action && (
                    <p className="text-[11px] text-emerald-800 font-semibold bg-emerald-50 p-2 rounded border border-emerald-200">
                      <strong>Verification:</strong> {step.verification_action}
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}

          {/* Execution Boundary Badge */}
          <div className="flex items-center gap-2 pt-2 text-[10px] text-slate-500 border-t border-indigo-100">
            <span className="material-symbols-outlined text-xs text-slate-400">verified_user</span>
            <span>Read-Only Source Intelligence &amp; Runtime Verification • Zero autonomous code modifications, mutations, or deployments made.</span>
          </div>
        </div>
      )}


      {/* 4. Steps (Numbered Checkboxes) */}
      <div className="space-y-3">
        <h3 className="text-sm font-bold text-gray-900">
          Steps
        </h3>

        {data.openQuestions && data.openQuestions.length > 0 && (
          <div className="p-3 bg-blue-50 rounded-lg border border-blue-200 text-xs text-blue-900 space-y-1" role="note">
            <p className="font-semibold">Confirm with the requester before changing anything:</p>
            <ul className="list-disc pl-5">
              {data.openQuestions.map((q, i) => <li key={i}>{q}</li>)}
            </ul>
          </div>
        )}
        {data.verificationStatus === 'needs_review' && (
          <div className="p-3 bg-amber-50 rounded-lg border border-amber-300 text-xs text-amber-900 space-y-1" role="alert">
            <p className="font-semibold">Review this guide before following it.</p>
            <p>An automatic check found possible differences between this guide and the ticket:</p>
            <ul className="list-disc pl-5">
              {data.verificationIssues.map((issue, i) => <li key={i}>{issue}</li>)}
            </ul>
          </div>
        )}
        {data.verificationStatus === 'unverified' && data.status === 'ok' && !data.noManual && data.steps.length > 0 && (
          <p className="text-[11px] text-gray-500">This guide could not be automatically checked against the ticket.</p>
        )}
        {data.status === 'stale' && (
          <div className="p-3 bg-amber-50 rounded-lg border border-amber-200 text-xs text-amber-900" role="status">
            Showing the last saved guide for this ticket. The AI service could not be reached to refresh it.
            {onRetry && (
              <button type="button" onClick={onRetry} className="ml-2 underline font-semibold cursor-pointer">Refresh</button>
            )}
          </div>
        )}
        {data.status === 'unavailable' ? (
          <div className="p-4 bg-amber-50 rounded-xl border border-amber-200 text-xs text-amber-900 leading-relaxed space-y-2" role="status">
            <p className="font-semibold">The solution guide is temporarily unavailable.</p>
            <p>
              The AI service could not be reached, so no guide was generated. This does not mean there is no guide for this ticket.
              {data.retryAfterSeconds ? ` Please try again in about ${data.retryAfterSeconds} seconds.` : ' Please try again shortly.'}
            </p>
            {onRetry && (
              <button
                type="button"
                onClick={onRetry}
                className="px-3 py-1.5 rounded-lg bg-amber-600 text-white text-xs font-bold hover:bg-amber-700 transition-colors cursor-pointer"
              >
                Try again
              </button>
            )}
          </div>
        ) : data.noManual ? (
          <div className="p-4 bg-gray-50 rounded-xl border border-gray-200/80 text-xs text-gray-600 leading-relaxed space-y-1">
            <p className="font-semibold text-gray-800">
              We do not have a verified step-by-step manual for this specific ticket yet.
            </p>
            <p>
              Review the similar past tickets below or let the agent handle it automatically.
            </p>
          </div>
        ) : (
          <div className="space-y-4 pt-1">
            {data.steps.map((step) => {
              const isChecked = Boolean(completedSteps[step.id]);
              return (
                <div key={step.id} className="flex items-start gap-3.5 group">
                  <input
                    type="checkbox"
                    id={`manual-step-${step.id}`}
                    checked={isChecked}
                    onChange={() => toggleStep(step.id)}
                    className="h-4 w-4 rounded border-gray-300 text-blue-600 focus:ring-blue-500 cursor-pointer mt-0.5 shrink-0"
                  />
                  <div className="min-w-0 space-y-1">
                    <label
                      htmlFor={`manual-step-${step.id}`}
                      className={`text-sm font-bold leading-snug cursor-pointer block ${
                        isChecked ? 'line-through text-gray-400' : 'text-gray-900'
                      }`}
                    >
                      {step.title}
                    </label>
                    <p className={`text-xs leading-relaxed ${isChecked ? 'text-gray-400' : 'text-gray-700'}`}>
                      {step.instructions}
                    </p>
                    {step.link && step.link.url && (
                      <div className="pt-0.5">
                        {isPasswordReset && (onOpenPasswordModal || onExecuteAgent) ? (
                          <button
                            type="button"
                            onClick={() => {
                              if (onOpenPasswordModal) onOpenPasswordModal();
                              else if (onExecuteAgent) onExecuteAgent();
                            }}
                            className="text-xs font-bold text-blue-700 hover:text-blue-900 inline-flex items-center gap-1.5 cursor-pointer bg-blue-50 hover:bg-blue-100 px-3 py-1 rounded-lg border border-blue-200 transition-colors shadow-2xs"
                            title="Open in-app password reset pop-up"
                          >
                            <span className="material-symbols-outlined text-sm text-blue-600">vpn_key</span>
                            <span>Set User Password (In-App Pop-Up)</span>
                          </button>
                        ) : (
                          <a
                            href={step.link.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-xs font-semibold text-blue-600 hover:text-blue-800 hover:underline inline-flex items-center gap-1 cursor-pointer"
                          >
                            <span>{step.link.label || 'Open in Salesforce'}</span>
                            <span>↗</span>
                          </a>
                        )}
                      </div>
                    )}
                    {step.expectedResult && (
                      <p className="text-xs text-emerald-700 font-medium leading-relaxed pt-0.5">
                        {step.expectedResult}
                      </p>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 5. If something goes wrong */}
      {data.ifSomethingGoesWrong.length > 0 && (
        <div className="space-y-2.5 pt-2">
          <h3 className="text-sm font-bold text-gray-900">
            If something goes wrong
          </h3>
          <ul className="space-y-2 pl-4 list-disc text-xs text-gray-700 leading-relaxed">
            {data.ifSomethingGoesWrong.map((item, idx) => (
              <li key={idx}>
                <span className="font-bold text-gray-900">{item.problem} </span>
                <span>{item.whatToDo}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* 6. Would you rather not do it by hand? Box (hidden for code engineering tickets) */}
      {!isCodeEngineering && onExecuteAgent && (
      <div className="rounded-xl border border-gray-200 bg-gray-50/70 p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h4 className="text-sm font-bold text-gray-900">
            {isPasswordReset ? "Reset password with the agent?" : "Would you rather not do it by hand?"}
          </h4>
          <p className="text-xs text-gray-600 mt-0.5 leading-relaxed">
            {isPasswordReset 
              ? "The agent will pop up a window for you to select or generate a password, then apply it directly to Salesforce without redirecting." 
              : "The agent can do these steps for you. It takes about 20 seconds once an administrator approves."}
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            if (isPasswordReset && onOpenPasswordModal) {
              onOpenPasswordModal();
            } else {
              onExecuteAgent();
            }
          }}
          disabled={isExecuting}
          className="h-9 px-4 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-xs font-bold shadow-xs transition-all active:scale-95 disabled:opacity-50 shrink-0 cursor-pointer flex items-center gap-1.5"
        >
          {isPasswordReset && <span className="material-symbols-outlined text-sm">vpn_key</span>}
          <span>{isExecuting ? 'Agent Running...' : isPasswordReset ? 'Enter Password & Reset via Agent' : 'Let the agent do it'}</span>
        </button>
      </div>
      )}

      {/* 7. Bottom Line: See similar tickets + Was this helpful */}
      <div className="flex flex-wrap items-center justify-between gap-4 pt-2 text-xs border-t border-gray-100">
        <div>
          {data.evidence.similarCount > 0 ? (
            <button
              type="button"
              onClick={() => setShowSimilarModal(true)}
              className="text-blue-600 hover:text-blue-800 hover:underline font-medium cursor-pointer"
            >
              See the {data.evidence.similarCount} similar tickets
            </button>
          ) : (
            <span className="text-gray-400">
              No similar tickets recorded yet
            </span>
          )}
        </div>

        <div className="flex items-center gap-2 text-gray-500">
          <span>Was this helpful?</span>
          {feedbackGiven ? (
            <span className="text-emerald-600 font-semibold">
              Thank you for your feedback!
            </span>
          ) : (
            <div className="inline-flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setFeedbackGiven('yes')}
                className="px-2.5 py-1 rounded border border-gray-200 hover:bg-gray-50 text-gray-700 font-medium cursor-pointer transition-colors"
              >
                Yes
              </button>
              <button
                type="button"
                onClick={() => setFeedbackGiven('no')}
                className="px-2.5 py-1 rounded border border-gray-200 hover:bg-gray-50 text-gray-700 font-medium cursor-pointer transition-colors"
              >
                No
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Modal for Similar Past Tickets */}
      {showSimilarModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50 backdrop-blur-xs animate-in fade-in">
          <div className="bg-white rounded-2xl max-w-lg w-full max-h-[80vh] overflow-y-auto p-6 space-y-4 shadow-xl border border-gray-200">
            <div className="flex items-center justify-between border-b pb-3">
              <h4 className="font-bold text-gray-900 text-sm">
                Similar Past Tickets ({data.similarTickets.length})
              </h4>
              <button
                onClick={() => setShowSimilarModal(false)}
                className="text-gray-400 hover:text-gray-600 font-bold text-base cursor-pointer"
              >
                ✕
              </button>
            </div>
            <div className="space-y-3">
              {data.similarTickets.length > 0 ? (
                data.similarTickets.map((t, idx) => (
                  <div key={idx} className="p-3 bg-gray-50 rounded-lg border border-gray-100 text-xs space-y-1">
                    <div className="flex items-center justify-between font-bold text-gray-900">
                      <span>{t.ticket_id || `Historical Ticket ${idx + 1}`}</span>
                      {t.turnaround_days && (
                        <span className="text-gray-500 font-normal">
                          Closed in ~{Math.round(t.turnaround_days)} days
                        </span>
                      )}
                    </div>
                    <p className="text-gray-700 font-medium">{t.title}</p>
                    {t.rca_text && (
                      <p className="text-gray-500 italic">
                        Resolution note: {t.rca_text}
                      </p>
                    )}
                  </div>
                ))
              ) : (
                <p className="text-xs text-gray-500">
                  No historical ticket notes available for this project.
                </p>
              )}
            </div>
            <div className="pt-2 flex justify-end">
              <button
                onClick={() => setShowSimilarModal(false)}
                className="px-4 py-2 bg-gray-100 hover:bg-gray-200 rounded-lg text-xs font-semibold text-gray-800 cursor-pointer"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default ResolutionGuidanceCard;
