import React, { useState, useEffect } from 'react';
import { apiService } from '../../services/apiService';
import { formatErrorMessage } from '../../utils/notificationUtils';

export function EngineeringPlanCard({ ticketId, onPlanUpdated }) {
  const [plan, setPlan] = useState(null);
  const [versions, setVersions] = useState([]);
  const [selectedVersion, setSelectedVersion] = useState(null);
  const [loading, setLoading] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [approving, setApproving] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [revising, setRevising] = useState(false);
  const [isRevisionModalOpen, setIsRevisionModalOpen] = useState(false);
  const [revisionComments, setRevisionComments] = useState('');
  const [errorMessage, setErrorMessage] = useState(null);
  const [activeTab, setActiveTab] = useState('solution'); // 'solution', 'files', 'steps', 'risks', 'tests', 'validation'

  useEffect(() => {
    if (ticketId) {
      loadPlan();
      loadVersions();
    }
  }, [ticketId]);

  const loadPlan = async (targetPlanId = null) => {
    setLoading(true);
    setErrorMessage(null);
    try {
      let res;
      if (targetPlanId) {
        res = await apiService.getEngineeringPlanById(ticketId, targetPlanId);
      } else {
        res = await apiService.getTicketEngineeringPlan(ticketId);
      }
      if (res && res.has_plan !== false && res.metadata) {
        setPlan(res);
        setSelectedVersion(res.metadata.plan_version);
        if (onPlanUpdated) onPlanUpdated(res);
      } else {
        setPlan(null);
        if (onPlanUpdated) onPlanUpdated(null);
      }
    } catch (err) {
      console.debug("No engineering plan found or planner disabled:", err);
      setPlan(null);
    } finally {
      setLoading(false);
    }
  };

  const loadVersions = async () => {
    try {
      const vers = await apiService.getTicketEngineeringPlanVersions(ticketId);
      if (Array.isArray(vers)) {
        setVersions(vers);
      }
    } catch (e) {
      // Ignored if disabled or empty
    }
  };

  const handleGeneratePlan = async () => {
    setGenerating(true);
    setErrorMessage(null);
    try {
      const newPlan = await apiService.generateTicketEngineeringPlan(ticketId);
      setPlan(newPlan);
      await loadVersions();
      if (onPlanUpdated) onPlanUpdated(newPlan);
    } catch (err) {
      console.error("Failed to generate engineering plan:", err);
      setErrorMessage(formatErrorMessage(err, "Failed to generate engineering plan"));
    } finally {
      setGenerating(false);
    }
  };

  const handleApprovePlan = async () => {
    if (!plan?.metadata?.plan_id) return;
    const confirmed = window.confirm(
      "Approve this Engineering Plan?\n\n" +
      "NOTE: This approves the technical blueprint and engineering approach only. " +
      "It strictly does NOT modify code, execute repository changes, or deploy anything to Salesforce."
    );
    if (!confirmed) return;

    setApproving(true);
    setErrorMessage(null);
    try {
      await apiService.approveEngineeringPlan(ticketId, plan.metadata.plan_id);
      await loadPlan(plan.metadata.plan_id);
      await loadVersions();
      if (onPlanUpdated) onPlanUpdated();
    } catch (err) {
      console.error("Failed to approve engineering plan:", err);
      setErrorMessage(formatErrorMessage(err, "Failed to approve plan"));
    } finally {
      setApproving(false);
    }
  };

  const handleRejectPlan = async () => {
    if (!plan?.metadata?.plan_id) return;
    const reason = window.prompt("Enter rejection rationale:", "Proposed approach violates architectural requirements.");
    if (!reason) return;

    setRejecting(true);
    setErrorMessage(null);
    try {
      await apiService.rejectEngineeringPlan(ticketId, plan.metadata.plan_id, reason);
      await loadPlan(plan.metadata.plan_id);
      await loadVersions();
      if (onPlanUpdated) onPlanUpdated();
    } catch (err) {
      console.error("Failed to reject plan:", err);
      setErrorMessage(formatErrorMessage(err, "Failed to reject plan"));
    } finally {
      setRejecting(false);
    }
  };

  const handleSubmitRevision = async () => {
    if (!plan?.metadata?.plan_id || !revisionComments.trim()) return;
    setRevising(true);
    setErrorMessage(null);
    try {
      const revisedPlan = await apiService.requestEngineeringPlanRevision(
        ticketId,
        plan.metadata.plan_id,
        revisionComments.trim()
      );
      setPlan(revisedPlan);
      setIsRevisionModalOpen(false);
      setRevisionComments('');
      await loadVersions();
      if (onPlanUpdated) onPlanUpdated(revisedPlan);
    } catch (err) {
      console.error("Failed to request revision:", err);
      setErrorMessage(formatErrorMessage(err, "Failed to request revision"));
    } finally {
      setRevising(false);
    }
  };

  const getStatusBadge = (status) => {
    switch (status) {
      case 'APPROVED':
        return <span className="px-2.5 py-0.5 rounded-full text-xs font-black bg-emerald-100 text-emerald-800 border border-emerald-300">APPROVED (IMMUTABLE)</span>;
      case 'REVIEW_READY':
        return <span className="px-2.5 py-0.5 rounded-full text-xs font-black bg-blue-100 text-blue-800 border border-blue-300">REVIEW READY</span>;
      case 'REVISION_REQUESTED':
        return <span className="px-2.5 py-0.5 rounded-full text-xs font-black bg-amber-100 text-amber-800 border border-amber-300">REVISION REQUESTED</span>;
      case 'REJECTED':
        return <span className="px-2.5 py-0.5 rounded-full text-xs font-black bg-rose-100 text-rose-800 border border-rose-300">REJECTED</span>;
      case 'SUPERSEDED':
        return <span className="px-2.5 py-0.5 rounded-full text-xs font-black bg-slate-100 text-slate-600 border border-slate-300">SUPERSEDED</span>;
      default:
        return <span className="px-2.5 py-0.5 rounded-full text-xs font-black bg-slate-100 text-slate-800 border border-slate-300">{status || 'DRAFT'}</span>;
    }
  };

  const getRiskBadge = (risk) => {
    switch (risk) {
      case 'CRITICAL':
        return <span className="px-2 py-0.5 rounded text-[10px] font-black bg-red-100 text-red-900 border border-red-300 uppercase">CRITICAL RISK</span>;
      case 'HIGH':
        return <span className="px-2 py-0.5 rounded text-[10px] font-black bg-rose-100 text-rose-800 border border-rose-300 uppercase">HIGH RISK</span>;
      case 'MEDIUM':
        return <span className="px-2 py-0.5 rounded text-[10px] font-black bg-amber-100 text-amber-800 border border-amber-300 uppercase">MEDIUM RISK</span>;
      default:
        return <span className="px-2 py-0.5 rounded text-[10px] font-black bg-emerald-100 text-emerald-800 border border-emerald-300 uppercase">LOW RISK</span>;
    }
  };

  const getActionBadge = (action) => {
    switch (action) {
      case 'REMOVE':
        return <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-rose-200 text-rose-900 font-mono">REMOVE</span>;
      case 'ADD':
        return <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-200 text-emerald-900 font-mono">ADD</span>;
      case 'INVESTIGATE_FURTHER':
        return <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-purple-200 text-purple-900 font-mono">INVESTIGATE</span>;
      default:
        return <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-blue-200 text-blue-900 font-mono">MODIFY</span>;
    }
  };

  if (loading) {
    return (
      <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/30 shadow-xs flex items-center justify-center gap-3">
        <span className="material-symbols-outlined text-secondary animate-spin text-2xl">autorenew</span>
        <span className="text-sm font-semibold text-on-surface-variant">Loading AI Engineering Plan...</span>
      </div>
    );
  }

  if (!plan) {
    return (
      <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/30 shadow-xs flex flex-col items-center justify-center text-center gap-3">
        <div className="w-12 h-12 rounded-xl bg-secondary-container/20 text-secondary flex items-center justify-center">
          <span className="material-symbols-outlined text-3xl">architecture</span>
        </div>
        <div className="space-y-1 max-w-md">
          <h4 className="text-base font-bold text-on-surface">No Engineering Plan Generated</h4>
          <p className="text-xs text-on-surface-variant">
            Generate an evidence-based, technically detailed AI engineering blueprint for <strong>{ticketId}</strong>.
            The planner produces reviewable file change specifications, risk assessments, test plans, and rollback procedures.
          </p>
        </div>
        {errorMessage && (
          <div className="p-3 bg-rose-50 border border-rose-200 rounded-lg text-rose-900 text-xs font-mono max-w-lg">
            {errorMessage}
          </div>
        )}
        <button
          onClick={handleGeneratePlan}
          disabled={generating}
          className="mt-2 h-10 px-5 flex items-center gap-2 rounded-xl bg-secondary hover:bg-secondary/90 text-on-secondary text-xs font-bold shadow-sm transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
        >
          <span className="material-symbols-outlined text-lg">{generating ? "autorenew" : "psychology"}</span>
          <span>{generating ? "Generating Engineering Blueprint..." : "Generate AI Engineering Plan"}</span>
        </button>
      </div>
    );
  }

  const { metadata, problem_summary, diagnosis_summary, proposed_solution, file_changes, implementation_steps, risks, test_plan, rollback_plan, acceptance_criteria, review_checklist, validation_report } = plan;

  return (
    <div className="bg-surface-container-lowest rounded-xl border border-outline-variant/30 shadow-xs flex flex-col overflow-hidden">
      {/* Top Banner / Metadata Header */}
      <div className="p-5 border-b border-outline-variant/20 bg-surface-container-low/50 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-lg bg-secondary/10 text-secondary flex items-center justify-center shrink-0">
            <span className="material-symbols-outlined text-2xl">architecture</span>
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-extrabold text-on-surface">AI Code Change Planning Blueprint (Phase 4B)</span>
              {getStatusBadge(metadata.plan_status)}
              <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-200 text-slate-800">v{metadata.plan_version}</span>
            </div>
            <div className="flex flex-wrap items-center gap-3 text-xs text-on-surface-variant mt-0.5">
              <span>Repo: <strong className="font-mono">{metadata.repository_name || 'Standard Codebase'}</strong></span>
              <span>Branch: <strong className="font-mono">{metadata.source_branch}</strong></span>
              {metadata.source_commit_sha && (
                <span>Commit: <strong className="font-mono">{metadata.source_commit_sha.substring(0, 8)}</strong></span>
              )}
              {validation_report && (
                <span className={`font-bold ${validation_report.is_valid ? 'text-emerald-700' : 'text-rose-700'}`}>
                  Quality: {Math.round(validation_report.quality_score * 100)}% ({validation_report.completeness_status})
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Action Controls */}
        <div className="flex items-center gap-2">
          {versions.length > 1 && (
            <select
              value={metadata.plan_id}
              onChange={(e) => loadPlan(e.target.value)}
              className="h-8 px-2.5 rounded-lg border border-outline-variant text-xs bg-surface text-on-surface font-semibold cursor-pointer"
            >
              {versions.map(v => (
                <option key={v.plan_id} value={v.plan_id}>
                  v{v.version} - {v.status} ({Math.round(v.quality_score * 100)}%)
                </option>
              ))}
            </select>
          )}

          {metadata.plan_status === 'REVIEW_READY' && (
            <>
              <button
                onClick={() => setIsRevisionModalOpen(true)}
                disabled={revising}
                className="h-8 px-3 rounded-lg border border-amber-400 bg-amber-50 hover:bg-amber-100 text-amber-900 text-xs font-bold transition-all cursor-pointer flex items-center gap-1.5"
                title="Request revisions with human comments"
              >
                <span className="material-symbols-outlined text-sm">edit_note</span>
                Request Revision
              </button>

              <button
                onClick={handleRejectPlan}
                disabled={rejecting}
                className="h-8 px-3 rounded-lg border border-rose-300 bg-rose-50 hover:bg-rose-100 text-rose-900 text-xs font-bold transition-all cursor-pointer flex items-center gap-1.5"
                title="Reject this plan"
              >
                <span className="material-symbols-outlined text-sm">cancel</span>
                Reject Plan
              </button>

              <button
                onClick={handleApprovePlan}
                disabled={approving || !validation_report?.is_valid}
                className="h-8 px-4 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold shadow-sm transition-all cursor-pointer flex items-center gap-1.5 disabled:opacity-50"
                title="Approve engineering approach"
              >
                <span className="material-symbols-outlined text-sm">check_circle</span>
                <span>{approving ? "Approving..." : "Approve Approach"}</span>
              </button>
            </>
          )}

          {metadata.plan_status === 'APPROVED' && (
            <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-900 text-xs font-bold">
              <span className="material-symbols-outlined text-sm text-emerald-700">lock</span>
              Approach Approved & Frozen
            </span>
          )}
        </div>
      </div>

      {/* Zero Code-Modification Safety Notice */}
      <div className="bg-blue-50/70 border-b border-blue-200 px-5 py-2.5 flex items-center justify-between text-xs text-blue-900">
        <div className="flex items-center gap-2">
          <span className="material-symbols-outlined text-sm text-blue-700">shield</span>
          <span><strong>Planning Phase Only:</strong> This document specifies the recommended architecture and change strategy. It does not modify repository code, trigger commits, or execute commands.</span>
        </div>
        {metadata.plan_hash && (
          <span className="font-mono text-[10px] text-blue-700 bg-blue-100 px-2 py-0.5 rounded">
            SHA: {metadata.plan_hash.substring(0, 12)}...
          </span>
        )}
      </div>

      {/* Error message banner */}
      {errorMessage && (
        <div className="p-4 bg-rose-50 border-b border-rose-200 text-rose-900 text-xs font-mono">
          {errorMessage}
        </div>
      )}

      {/* Navigation Tabs */}
      <div className="flex items-center gap-1 border-b border-outline-variant/20 px-5 pt-3 bg-surface-container-lowest">
        {[
          { id: 'solution', label: 'Proposed Solution', icon: 'lightbulb' },
          { id: 'files', label: `File Changes (${file_changes.length})`, icon: 'description' },
          { id: 'steps', label: `Implementation Steps (${implementation_steps.length})`, icon: 'format_list_numbered' },
          { id: 'risks', label: `Risk Matrix (${risks.length})`, icon: 'warning' },
          { id: 'tests', label: `Test Plan (${test_plan.length})`, icon: 'science' },
          { id: 'validation', label: 'Quality & Review Checklist', icon: 'verified' }
        ].map(tab => (
          <button
            key={tab.id}
            onClick={() => setActiveTab(tab.id)}
            className={`px-3.5 py-2 text-xs font-bold rounded-t-lg transition-colors flex items-center gap-1.5 cursor-pointer ${
              activeTab === tab.id
                ? 'border-b-2 border-secondary text-secondary bg-surface-container-low/30'
                : 'text-on-surface-variant hover:text-on-surface'
            }`}
          >
            <span className="material-symbols-outlined text-sm">{tab.icon}</span>
            <span>{tab.label}</span>
          </button>
        ))}
      </div>

      {/* Tab Body Content */}
      <div className="p-5 flex flex-col gap-6">
        {/* TAB 1: SOLUTION & DIAGNOSIS */}
        {activeTab === 'solution' && (
          <div className="flex flex-col gap-5 animate-in fade-in duration-150">
            {/* Problem & Diagnosis Overview */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="p-4 rounded-xl border border-outline-variant/30 bg-surface-container-low/40 space-y-2">
                <span className="text-xs font-black uppercase text-on-surface-variant tracking-wider flex items-center gap-1.5">
                  <span className="material-symbols-outlined text-sm">report_problem</span>
                  Problem Summary
                </span>
                <p className="text-xs text-on-surface font-semibold">{problem_summary.reported_problem}</p>
                <div className="text-xs text-on-surface-variant space-y-1 pt-1">
                  <div><strong>Observed:</strong> {problem_summary.observed_behavior}</div>
                  <div><strong>Expected:</strong> {problem_summary.expected_behavior}</div>
                </div>
              </div>

              <div className="p-4 rounded-xl border border-outline-variant/30 bg-surface-container-low/40 space-y-2">
                <span className="text-xs font-black uppercase text-on-surface-variant tracking-wider flex items-center gap-1.5">
                  <span className="material-symbols-outlined text-sm">diagnosis</span>
                  Root-Cause Diagnosis ({diagnosis_summary.category})
                </span>
                <p className="text-xs text-on-surface font-semibold">{diagnosis_summary.primary_hypothesis}</p>
                <div className="text-xs text-on-surface-variant space-y-1 pt-1">
                  <div><strong>Confidence:</strong> <span className="uppercase font-bold text-secondary">{diagnosis_summary.diagnosis_confidence}</span> — {diagnosis_summary.confidence_explanation}</div>
                  {diagnosis_summary.missing_evidence && diagnosis_summary.missing_evidence.length > 0 && (
                    <div className="text-amber-800">
                      <strong>Missing Evidence:</strong> {diagnosis_summary.missing_evidence.join(', ')}
                    </div>
                  )}
                </div>
              </div>
            </div>

            {/* Proposed Engineering Solution */}
            <div className="p-4 rounded-xl border border-secondary/30 bg-secondary/5 space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-xs font-black uppercase text-secondary tracking-wider flex items-center gap-1.5">
                  <span className="material-symbols-outlined text-sm">psychology</span>
                  Recommended Engineering Approach
                </span>
              </div>
              <p className="text-sm font-bold text-on-surface">{proposed_solution.approach}</p>
              <div className="text-xs text-on-surface-variant space-y-2">
                <div><strong>Technical Rationale:</strong> {proposed_solution.rationale}</div>
                <div><strong>Expected Behavior After Implementation:</strong> {proposed_solution.expected_behavior_after_implementation}</div>
              </div>

              {proposed_solution.alternatives_considered && proposed_solution.alternatives_considered.length > 0 && (
                <div className="pt-2 border-t border-outline-variant/20">
                  <span className="text-[11px] font-extrabold uppercase text-on-surface-variant">Alternatives Considered &amp; Rejected:</span>
                  <ul className="list-disc list-inside text-xs text-on-surface-variant mt-1 space-y-0.5">
                    {proposed_solution.alternatives_considered.map((alt, i) => (
                      <li key={i}>
                        <strong>{alt.approach}:</strong> {alt.rejection_reason}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            {/* Acceptance Criteria */}
            <div className="p-4 rounded-xl border border-outline-variant/30 bg-surface-container-low/40 space-y-2">
              <span className="text-xs font-black uppercase text-on-surface-variant tracking-wider flex items-center gap-1.5">
                <span className="material-symbols-outlined text-sm">fact_check</span>
                Acceptance Criteria ({acceptance_criteria.length})
              </span>
              <div className="space-y-1.5">
                {acceptance_criteria.map(ac => (
                  <div key={ac.criterion_id} className="text-xs flex items-start gap-2 bg-white/60 p-2 rounded border border-outline-variant/20">
                    <span className="font-mono font-bold text-secondary text-[11px] shrink-0">{ac.criterion_id}:</span>
                    <div className="space-y-0.5">
                      <div className="font-semibold text-on-surface">{ac.description}</div>
                      <div className="text-[11px] text-on-surface-variant">Verify via: {ac.verification_method}</div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* TAB 2: FILE CHANGE PLAN */}
        {activeTab === 'files' && (
          <div className="flex flex-col gap-4 animate-in fade-in duration-150">
            <div className="text-xs text-on-surface-variant font-medium">
              Files targeted for modification based on grounded code intelligence. High-risk deletions or file removals require explicit justifications.
            </div>

            <div className="space-y-3">
              {file_changes.map((fc, idx) => (
                <div key={idx} className="p-4 rounded-xl border border-outline-variant/30 bg-surface-container-low/30 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-outline-variant/20 pb-2">
                    <div className="flex items-center gap-2 min-w-0">
                      {getActionBadge(fc.action)}
                      <span className="font-mono font-bold text-xs text-on-surface break-all">{fc.file_path}</span>
                      {fc.source_grounded ? (
                        <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-emerald-100 text-emerald-800">Grounded</span>
                      ) : (
                        <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-amber-100 text-amber-800">Unverified</span>
                      )}
                    </div>
                    {getRiskBadge(fc.risk_level)}
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs text-on-surface-variant">
                    <div><strong>Target Symbols:</strong> {fc.target_symbols && fc.target_symbols.length > 0 ? fc.target_symbols.join(', ') : 'N/A'}</div>
                    <div><strong>Current Role:</strong> {fc.current_role}</div>
                  </div>

                  <div className="p-2.5 rounded-lg bg-white/70 border border-outline-variant/20 text-xs space-y-1">
                    <div className="text-on-surface font-semibold">Change Description:</div>
                    <p className="text-on-surface-variant leading-relaxed">{fc.change_description}</p>
                  </div>

                  {fc.action === 'REMOVE' && fc.justification_for_removal && (
                    <div className="p-2 rounded bg-rose-50 border border-rose-200 text-xs text-rose-900">
                      <strong>Removal Justification:</strong> {fc.justification_for_removal}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* TAB 3: IMPLEMENTATION STEPS */}
        {activeTab === 'steps' && (
          <div className="flex flex-col gap-3 animate-in fade-in duration-150">
            <div className="text-xs text-on-surface-variant font-medium">
              Sequential, actionable implementation instructions. These steps serve as the contract for the future code implementation phase.
            </div>

            <div className="space-y-2.5">
              {implementation_steps.map(step => (
                <div key={step.step_number} className="p-3.5 rounded-xl border border-outline-variant/30 bg-surface-container-low/40 flex items-start gap-3">
                  <div className="w-7 h-7 rounded-full bg-secondary text-on-secondary font-bold text-xs flex items-center justify-center shrink-0">
                    {step.step_number}
                  </div>
                  <div className="space-y-1.5 min-w-0 flex-1 text-xs">
                    <div className="font-bold text-on-surface">{step.description}</div>
                    <div className="flex flex-wrap items-center gap-3 text-on-surface-variant">
                      <span>Target: <strong className="font-mono">{step.target_file}</strong></span>
                      {step.target_symbol && <span>Symbol: <strong className="font-mono">{step.target_symbol}</strong></span>}
                    </div>
                    <div className="text-[11px] text-on-surface-variant bg-white/60 p-2 rounded border border-outline-variant/10">
                      <div><strong>Expected Outcome:</strong> {step.expected_outcome}</div>
                      <div><strong>Verification:</strong> {step.verification_method}</div>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* TAB 4: RISK ASSESSMENT */}
        {activeTab === 'risks' && (
          <div className="flex flex-col gap-3 animate-in fade-in duration-150">
            <div className="text-xs text-on-surface-variant font-medium">
              Technical risk assessment covering functional, security, data integrity, and Salesforce governor limit impacts.
            </div>

            <div className="space-y-3">
              {risks.map(r => (
                <div key={r.risk_id} className="p-4 rounded-xl border border-outline-variant/30 bg-surface-container-low/40 space-y-2">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="font-mono font-bold text-xs text-secondary">{r.risk_id}</span>
                      <span className="text-xs font-bold text-on-surface uppercase">[{r.category}]</span>
                    </div>
                    {getRiskBadge(r.severity)}
                  </div>
                  <p className="text-xs font-semibold text-on-surface">{r.description}</p>
                  <div className="p-2.5 rounded-lg bg-white/70 border border-outline-variant/20 text-xs space-y-1 text-on-surface-variant">
                    <div><strong>Mitigation Strategy:</strong> {r.mitigation}</div>
                    <div><strong>Verification Requirement:</strong> {r.verification_requirement}</div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* TAB 5: TEST PLAN & ROLLBACK */}
        {activeTab === 'tests' && (
          <div className="flex flex-col gap-5 animate-in fade-in duration-150">
            {/* Test Cases */}
            <div className="space-y-3">
              <span className="text-xs font-black uppercase text-on-surface-variant tracking-wider flex items-center gap-1.5">
                <span className="material-symbols-outlined text-sm">science</span>
                Recommended Test Cases ({test_plan.length})
              </span>
              <div className="space-y-2.5">
                {test_plan.map(tc => (
                  <div key={tc.test_id} className="p-3.5 rounded-xl border border-outline-variant/30 bg-surface-container-low/40 space-y-1.5 text-xs">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-bold text-secondary">{tc.test_id}</span>
                        <span className="font-bold text-on-surface">{tc.test_description}</span>
                      </div>
                      <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-200 text-slate-800 uppercase">{tc.test_type}</span>
                    </div>
                    <div className="text-on-surface-variant">
                      <div><strong>Scenario:</strong> {tc.scenario}</div>
                      <div><strong>Expected Outcome:</strong> {tc.expected_outcome}</div>
                      {tc.salesforce_considerations && (
                        <div className="text-blue-900 font-medium">Salesforce Consideration: {tc.salesforce_considerations}</div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {/* Rollback Strategy */}
            <div className="p-4 rounded-xl border border-amber-300 bg-amber-50/60 space-y-2.5">
              <span className="text-xs font-black uppercase text-amber-900 tracking-wider flex items-center gap-1.5">
                <span className="material-symbols-outlined text-sm">undo</span>
                Rollback Strategy &amp; Procedure
              </span>
              <p className="text-xs font-semibold text-amber-950">{rollback_plan.strategy}</p>
              <div className="space-y-1">
                <span className="text-[11px] font-extrabold uppercase text-amber-900">Revert Steps:</span>
                <ol className="list-decimal list-inside text-xs text-amber-950 space-y-0.5">
                  {rollback_plan.revert_procedure.map((step, idx) => (
                    <li key={idx}>{step}</li>
                  ))}
                </ol>
              </div>
            </div>
          </div>
        )}

        {/* TAB 6: VALIDATION & REVIEW CHECKLIST */}
        {activeTab === 'validation' && (
          <div className="flex flex-col gap-4 animate-in fade-in duration-150">
            {/* Validation Report */}
            {validation_report && (
              <div className={`p-4 rounded-xl border ${validation_report.is_valid ? 'border-emerald-300 bg-emerald-50/60' : 'border-rose-300 bg-rose-50/60'} space-y-2`}>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-black uppercase tracking-wider flex items-center gap-1.5">
                    <span className="material-symbols-outlined text-sm">verified</span>
                    Deterministic Plan Quality Report
                  </span>
                  <span className={`px-2 py-0.5 rounded text-xs font-extrabold ${validation_report.is_valid ? 'bg-emerald-200 text-emerald-900' : 'bg-rose-200 text-rose-900'}`}>
                    {validation_report.is_valid ? 'VALIDATED' : 'BLOCKED'}
                  </span>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs pt-1">
                  <div>Schema: <strong>{validation_report.schema_checks_passed ? 'Passed' : 'Failed'}</strong></div>
                  <div>Grounding: <strong>{validation_report.source_grounding_passed ? 'Passed' : 'Failed'}</strong></div>
                  <div>Consistency: <strong>{validation_report.consistency_checks_passed ? 'Passed' : 'Failed'}</strong></div>
                  <div>Security: <strong>{validation_report.security_checks_passed ? 'Passed' : 'Failed'}</strong></div>
                </div>

                {validation_report.blocking_issues && validation_report.blocking_issues.length > 0 && (
                  <div className="p-2.5 rounded bg-rose-100 border border-rose-300 text-xs text-rose-950 space-y-1 mt-2">
                    <div className="font-bold">Blocking Issues (Must be resolved before approval):</div>
                    <ul className="list-disc list-inside">
                      {validation_report.blocking_issues.map((b, i) => (
                        <li key={i}>{b}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}

            {/* Human Review Checklist */}
            <div className="p-4 rounded-xl border border-outline-variant/30 bg-surface-container-low/40 space-y-3">
              <span className="text-xs font-black uppercase text-on-surface-variant tracking-wider flex items-center gap-1.5">
                <span className="material-symbols-outlined text-sm">checklist</span>
                Lead Reviewer Checklist
              </span>
              <div className="space-y-2 text-xs text-on-surface-variant">
                <div className="flex items-start gap-2">
                  <span className="material-symbols-outlined text-sm text-secondary shrink-0">check_box</span>
                  <div><strong>Diagnosis Grounding:</strong> {review_checklist.diagnosis_correctness}</div>
                </div>
                <div className="flex items-start gap-2">
                  <span className="material-symbols-outlined text-sm text-secondary shrink-0">check_box</span>
                  <div><strong>Scope Integrity:</strong> {review_checklist.file_selection_scope}</div>
                </div>
                <div className="flex items-start gap-2">
                  <span className="material-symbols-outlined text-sm text-secondary shrink-0">check_box</span>
                  <div><strong>Logic Soundness:</strong> {review_checklist.proposed_logic_soundness}</div>
                </div>
                <div className="flex items-start gap-2">
                  <span className="material-symbols-outlined text-sm text-secondary shrink-0">check_box</span>
                  <div><strong>Security &amp; Sharing:</strong> {review_checklist.security_implications}</div>
                </div>
                <div className="flex items-start gap-2">
                  <span className="material-symbols-outlined text-sm text-secondary shrink-0">check_box</span>
                  <div><strong>Rollback Feasibility:</strong> {review_checklist.rollback_feasibility}</div>
                </div>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Revision Request Modal */}
      {isRevisionModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-xs p-4 animate-in fade-in">
          <div className="bg-surface rounded-2xl border border-outline-variant shadow-2xl max-w-lg w-full p-6 space-y-4">
            <div className="flex items-center justify-between border-b border-outline-variant/30 pb-3">
              <div className="flex items-center gap-2">
                <span className="material-symbols-outlined text-amber-600">edit_note</span>
                <h3 className="text-sm font-bold text-on-surface">Request Engineering Plan Revision</h3>
              </div>
              <button
                onClick={() => setIsRevisionModalOpen(false)}
                className="text-on-surface-variant hover:text-on-surface cursor-pointer"
              >
                <span className="material-symbols-outlined text-lg">close</span>
              </button>
            </div>

            <p className="text-xs text-on-surface-variant">
              Specify reviewer feedback and instructions for the AI planner. A new plan version will be generated incorporating your comments.
            </p>

            <textarea
              value={revisionComments}
              onChange={(e) => setRevisionComments(e.target.value)}
              placeholder="e.g., Narrow the file changes to only AccountTriggerHandler; add bulk test scenarios for 200 records; clarify null guard check."
              rows={4}
              className="w-full p-3 rounded-xl border border-outline-variant text-xs bg-surface font-sans text-on-surface focus:outline-none focus:ring-2 focus:ring-secondary/50 resize-none"
            />

            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                onClick={() => setIsRevisionModalOpen(false)}
                className="px-4 py-2 text-xs font-semibold rounded-lg hover:bg-surface-container cursor-pointer"
              >
                Cancel
              </button>
              <button
                onClick={handleSubmitRevision}
                disabled={revising || !revisionComments.trim()}
                className="px-4 py-2 text-xs font-bold rounded-lg bg-amber-600 hover:bg-amber-700 text-white cursor-pointer disabled:opacity-50"
              >
                {revising ? "Generating Revision..." : "Submit Revision Request"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
