import React, { useState } from 'react';
import { apiService } from '../services/apiService';
import { formatErrorMessage } from '../utils/notificationUtils';

export function ApprovalWarningModal({ isOpen, onClose, ticket, planData, onApproved, onRejected }) {
  const [isExecuting, setIsExecuting] = useState(false);
  const [isRejecting, setIsRejecting] = useState(false);
  const [rejectReason, setRejectReason] = useState('');
  const [errorMessage, setErrorMessage] = useState(null);

  if (!isOpen || !planData) return null;

  const issueKey = planData.issue_key || planData.ticket_key || ticket?.id || 'TICKET';
  const projectId = planData.project_id || (issueKey.includes('-') ? issueKey.split('-')[0] : 'KAN');
  const classification = planData.classification || {};
  const secEval = classification.security_eval || {};
  const effortEval = classification.agent_effort_eval || {};
  
  const approvalReasons = planData.approval_reasons || (planData.security_warning ? [planData.security_warning] : ['Human permission required before Salesforce execution.']);
  const warningNotes = approvalReasons.join(' | ');

  const rawSteps = (planData.operations && planData.operations.length > 0) 
    ? planData.operations 
    : (planData.proposed_plan && planData.proposed_plan.length > 0)
    ? planData.proposed_plan
    : (planData.proposed_steps || []);

  const stepsList = rawSteps.map((s, idx) => ({
    step_number: s.step_number || idx + 1,
    target_system: typeof s.target_system === 'object' ? JSON.stringify(s.target_system) : String(s.target_system || 'Salesforce CRM'),
    action: typeof (s.action || s.op || s.tool) === 'object' ? JSON.stringify(s.action || s.op || s.tool) : String(s.action || s.op || s.tool || 'EXECUTE_MUTATION'),
    object_name: typeof (s.object_name || s.email || s.permission_set_name || s.username_or_email || s.target_user_id) === 'object' ? JSON.stringify(s.object_name || s.email || s.permission_set_name || s.username_or_email || s.target_user_id) : String(s.object_name || s.email || s.permission_set_name || s.username_or_email || s.target_user_id || 'User / Record'),
    risk_level: String(s.risk_level || (planData.tier === 3 ? 'CRITICAL' : planData.tier === 2 ? 'HIGH' : 'MEDIUM'))
  }));

  const handleGrantPermission = async () => {
    setIsExecuting(true);
    setErrorMessage(null);
    try {
      let response;
      if (planData?.is_code_task || planData?.task_id) {
        response = await apiService.approveCodeExecutionPlan({
          issue_key: issueKey,
          plan_hash: planData?.plan_hash,
          reviewer_id: 'user',
          reviewer_email: 'reviewer@ams.internal'
        });
      } else {
        response = await apiService.approvePlan(issueKey, { plan_hash: planData?.plan_hash });
      }
      if (onApproved) onApproved(response);
      onClose();
    } catch (err) {
      console.error("Permission execution failed:", err);
      setErrorMessage(formatErrorMessage(err, "Failed to execute approved plan."));
    } finally {
      setIsExecuting(false);
    }
  };

  const handleRejectPlan = async () => {
    setIsRejecting(true);
    try {
      const response = await apiService.rejectPlan(issueKey, { reason: rejectReason || 'Rejected by Human Reviewer' });
      if (onRejected) onRejected(response);
      onClose();
    } catch (err) {
      console.error("Rejection failed:", err);
    } finally {
      setIsRejecting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4 animate-fade-in">
      <div className="bg-surface rounded-2xl border border-outline/30 shadow-2xl max-w-2xl w-full overflow-hidden flex flex-col max-h-[90vh]">
        
        {/* Header with Security Risk Callout */}
        <div className="bg-amber-100 border-b border-amber-300 p-5 flex items-start gap-4">
          <div className="p-3 bg-amber-200 text-amber-800 rounded-xl">
            <span className="material-symbols-outlined text-3xl font-bold">warning</span>
          </div>
          <div className="flex-1">
            <div className="flex items-center gap-2">
              <span className="text-xs font-black uppercase tracking-wider px-2.5 py-0.5 rounded bg-amber-200 text-amber-900 border border-amber-400">
                Tier 2 Warning Gate
              </span>
              <span className="text-xs font-bold px-2 py-0.5 rounded bg-secondary/20 text-secondary border border-secondary/30">
                {projectId}
              </span>
            </div>
            <h3 className="text-lg font-black text-slate-900 mt-1">
              Human Permission Required for {issueKey}
            </h3>
            <p className="text-sm text-amber-950 mt-1 font-bold leading-relaxed">
              {warningNotes}
            </p>
          </div>
          <button 
            onClick={onClose}
            className="text-slate-600 hover:text-slate-900 p-1 rounded-lg transition-colors"
          >
            <span className="material-symbols-outlined font-bold">close</span>
          </button>
        </div>

        {/* Modal Body */}
        <div className="p-6 overflow-y-auto space-y-6 flex-1 text-sm text-on-surface-variant">
          
          {/* Risk & Effort Metrics Grid */}
          <div className="grid grid-cols-2 gap-4">
            <div className="p-4 rounded-xl bg-amber-50 border border-amber-200 flex flex-col gap-1">
              <span className="text-xs text-amber-800 font-bold uppercase tracking-wider">Security Risk Score</span>
              <div className="flex items-baseline gap-2">
                <span className="text-2xl font-black text-amber-700">{secEval.security_risk_score || 6}/10</span>
                <span className="text-xs text-amber-900 font-extrabold">(Medium Risk)</span>
              </div>
            </div>

            <div className="p-4 rounded-xl bg-blue-50 border border-blue-200 flex flex-col gap-1">
              <span className="text-xs text-blue-800 font-bold uppercase tracking-wider">Agent Technical Effort</span>
              <div className="flex items-baseline gap-2">
                <span className="text-2xl font-black text-blue-700">{effortEval.agent_effort_score || 5}/10</span>
                <span className="text-xs text-blue-900 font-extrabold">({stepsList.length} Steps)</span>
              </div>
            </div>
          </div>


          {/* Explicit Code Execution Warning Banner (Phase 7) */}
          {(planData?.is_code_task || planData?.task_id || planData?.repo_name || planData?.task_subtype) && (
            <div className="p-3.5 rounded-xl bg-amber-500/10 border-2 border-amber-500/40 text-amber-950 text-xs flex items-start gap-3">
              <span className="material-symbols-outlined text-lg text-amber-700 shrink-0 mt-0.5">shield</span>
              <div className="space-y-1">
                <p className="font-extrabold uppercase tracking-wide text-amber-900 text-[11px]">
                  Approval Boundary Disclaimer
                </p>
                <p className="font-medium text-amber-950 leading-relaxed">
                  Approving this implementation plan authorizes isolated sandbox source-code modification and automated testing. It <strong>does NOT approve merging to the main branch</strong> or <strong>deploying code to production</strong>.
                </p>
              </div>
            </div>
          )}

          {/* Proposed Agent Steps Table */}
          <div>
            <h4 className="text-xs font-bold uppercase tracking-wider text-on-surface mb-3 flex items-center gap-2">
              <span className="material-symbols-outlined text-base text-secondary">smart_toy</span>
              Proposed Autonomous Steps Upon Permission
            </h4>
            
            <div className="border border-outline/20 rounded-xl overflow-hidden bg-surface">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-surface-variant/50 text-on-surface-variant font-semibold border-b border-outline/20">
                    <th className="py-2.5 px-3">#</th>
                    <th className="py-2.5 px-3">Target</th>
                    <th className="py-2.5 px-3">Action</th>
                    <th className="py-2.5 px-3">Object</th>
                    <th className="py-2.5 px-3">Risk</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-outline/10 text-on-surface">
                  {stepsList.map((step, idx) => (
                    <tr key={idx} className="hover:bg-surface-variant/20 transition-colors">
                      <td className="py-2.5 px-3 font-mono font-bold text-secondary">{step.step_number || idx + 1}</td>
                      <td className="py-2.5 px-3 font-mono text-on-surface-variant">{step.target_system || 'Salesforce'}</td>
                      <td className="py-2.5 px-3 font-semibold text-primary">{step.action}</td>
                      <td className="py-2.5 px-3 font-mono text-on-surface">{step.object_name}</td>
                      <td className="py-2.5 px-3">
                        <span className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase ${
                          step.risk_level === 'HIGH' ? 'bg-error/20 text-error' : 'bg-warning/20 text-warning'
                        }`}>
                          {step.risk_level || 'MEDIUM'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {errorMessage && (
            <div className="p-3 bg-error/10 border border-error/30 rounded-xl text-error text-xs">
              {formatErrorMessage(errorMessage)}
            </div>
          )}
        </div>

        {/* Modal Footer Actions */}
        <div className="p-4 bg-surface-variant/30 border-t border-outline/20 flex items-center justify-between gap-3">
          <button
            onClick={() => setIsRejecting(!isRejecting)}
            disabled={isExecuting}
            className="px-4 py-2 text-xs font-semibold rounded-xl border border-error/30 text-error hover:bg-error/10 transition-all disabled:opacity-50"
          >
            {isRejecting ? 'Cancel Rejection' : 'Reject Plan'}
          </button>

          {isRejecting ? (
            <div className="flex items-center gap-2 flex-1 justify-end">
              <input
                type="text"
                placeholder="Reason for rejection..."
                value={rejectReason}
                onChange={(e) => setRejectReason(e.target.value)}
                className="px-3 py-1.5 text-xs bg-surface border border-outline/30 rounded-lg text-on-surface focus:outline-none focus:border-error flex-1"
              />
              <button
                onClick={handleRejectPlan}
                disabled={isExecuting}
                className="px-4 py-2 text-xs font-bold rounded-xl bg-error text-on-error hover:bg-error/90 transition-all shadow-md"
              >
                Confirm Reject
              </button>
            </div>
          ) : (
            <div className="flex items-center gap-3">
              <button
                onClick={onClose}
                disabled={isExecuting}
                className="px-4 py-2 text-xs font-semibold rounded-xl text-on-surface-variant hover:text-on-surface hover:bg-surface-variant/50 transition-all"
              >
                Cancel
              </button>
              
              <button
                onClick={handleGrantPermission}
                disabled={isExecuting}
                className="px-5 py-2.5 text-xs font-bold rounded-xl bg-gradient-to-r from-secondary to-primary text-on-secondary shadow-lg hover:brightness-110 active:scale-95 transition-all flex items-center gap-2 disabled:opacity-50"
              >
                {isExecuting ? (
                  <>
                    <span className="material-symbols-outlined text-base animate-spin">autorenew</span>
                    Executing in Salesforce...
                  </>
                ) : (
                  <>
                    <span className="material-symbols-outlined text-base">check_circle</span>
                    Grant Permission & Execute
                  </>
                )}
              </button>
            </div>
          )}
        </div>

      </div>
    </div>
  );
}
