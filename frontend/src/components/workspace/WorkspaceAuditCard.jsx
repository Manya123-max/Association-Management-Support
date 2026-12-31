import React from 'react';
import { formatErrorMessage } from '../../utils/notificationUtils';

export function WorkspaceAuditCard({ liveRun, planData, executionError, ticket, specialistName }) {
  return (
    <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <span className="text-base font-bold text-on-surface flex items-center gap-2">
          <span className="material-symbols-outlined text-base text-secondary">fact_check</span>Audit Inspection &amp; Reasoning Trail
        </span>
        {liveRun?.run_id && (
          <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-surface-container text-secondary font-bold">
            Run #{liveRun.run_id}
          </span>
        )}
      </div>

      <div className={`p-3.5 rounded-lg text-xs font-medium leading-relaxed border-l-4 ${liveRun?.status === 'fallback_to_human' ? 'bg-amber-500/10 text-on-surface border-amber-500' : 'bg-surface-container-low text-on-surface border-secondary'}`}>
        <div className="flex items-center justify-between mb-1">
          <span className={`font-extrabold uppercase text-[10px] ${liveRun?.status === 'fallback_to_human' ? 'text-amber-700' : 'text-secondary'}`}>
            {liveRun?.status === 'fallback_to_human' ? '⚠️ Human Remediation Runbook Required:' : 'Reasoning Trail Log:'}
          </span>
          {liveRun?.fallback_category && (
            <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-700">
              {String(liveRun.fallback_category || '')}
            </span>
          )}
        </div>
        {liveRun?.human_remediation_guidance?.remediation_steps && Array.isArray(liveRun.human_remediation_guidance.remediation_steps) && liveRun.human_remediation_guidance.remediation_steps.length > 0 ? (
          <div className="space-y-2 pt-1">
            <p className="font-normal text-on-surface leading-normal">{typeof liveRun.human_remediation_guidance.root_cause === 'string' ? liveRun.human_remediation_guidance.root_cause : JSON.stringify(liveRun.human_remediation_guidance.root_cause || '')}</p>
            <div className="bg-surface-container-lowest p-2.5 rounded border border-outline-variant/20 space-y-1">
              <span className="text-[10px] font-bold uppercase tracking-wider text-amber-700 block">3-Step Resolution Guide:</span>
              <ol className="list-decimal list-inside space-y-1 text-xs text-on-surface font-normal">
                {liveRun.human_remediation_guidance.remediation_steps.map((st, i) => (
                  <li key={i}>{typeof st === 'string' ? st : JSON.stringify(st)}</li>
                ))}
              </ol>
            </div>
          </div>
        ) : (liveRun?.tool_used && liveRun?.status === 'completed') ? (
          <span>
            AI Reasoner selected tool: <strong className="font-mono text-secondary">{typeof liveRun.tool_used === 'object' ? JSON.stringify(liveRun.tool_used) : String(liveRun.tool_used)}</strong>. Executed on Salesforce org. Created Record ID: <strong className="font-mono text-on-surface">{typeof liveRun.salesforce_id === 'object' ? JSON.stringify(liveRun.salesforce_id) : String(liveRun.salesforce_id || 'Success')}</strong>.
          </span>
        ) : (liveRun?.status === 'awaiting_approval' || planData?.status === 'PENDING_APPROVAL') ? (
          <span>
            AI Reasoner generated plan: <strong className="font-mono text-amber-700">{typeof (planData?.plan_summary || liveRun?.tool_used) === 'object' ? JSON.stringify(planData?.plan_summary || liveRun?.tool_used) : String(planData?.plan_summary || liveRun?.tool_used || 'Awaiting Approval')}</strong>. Execution paused awaiting authorization.
          </span>
        ) : (executionError || liveRun?.error || liveRun?.status === 'error') ? (
          <div className="space-y-1 text-rose-950">
            <span className="font-extrabold text-rose-800 text-[11px] block uppercase tracking-wider flex items-center gap-1">
              <span className="material-symbols-outlined text-sm text-rose-700">warning</span>
              Execution Blocker Detail:
            </span>
            <div className="p-2.5 rounded bg-rose-100/90 border border-rose-300 font-mono text-xs whitespace-pre-wrap break-all text-rose-950 font-semibold">
              {formatErrorMessage(executionError || liveRun?.error, 'Operation execution encountered a blocker.')}
            </div>
          </div>
        ) : ticket.agentReasoningText ? (
          typeof ticket.agentReasoningText === 'string' ? ticket.agentReasoningText : JSON.stringify(ticket.agentReasoningText)
        ) : (
          `Awaiting execution. AI Reasoner is prepared to ingest ticket ${String(ticket.id || '')} and delegate to ${specialistName}.`
        )}
      </div>

      <div className="max-h-52 overflow-y-auto space-y-1.5 text-xs text-on-surface-variant pr-1 pt-1 font-mono">
        {liveRun && Array.isArray(liveRun.steps) && liveRun.steps.length > 0 ? (
          liveRun.steps.map((s, idx) => {
            const timeStr = s.timestamp
              ? new Date(s.timestamp * 1000).toLocaleTimeString()
              : (liveRun.started_at ? new Date((liveRun.started_at + idx * 1.5) * 1000).toLocaleTimeString() : '—');
            return (
              <div key={idx} className="flex items-start justify-between gap-2 py-1 border-b border-outline-variant/10 last:border-0">
                <div className="flex items-start gap-2 min-w-0">
                  <span className="text-on-surface shrink-0 font-bold">{timeStr}</span>
                  <span className={`truncate ${s.status === 'running' ? 'text-secondary font-bold animate-pulse' : 'text-on-surface'}`}>
                    {typeof s.step === 'string' ? s.step : JSON.stringify(s.step || '')} {s.detail ? `— ${typeof s.detail === 'string' ? s.detail : JSON.stringify(s.detail)}` : ''}
                  </span>
                </div>
                <span className={`text-[9px] font-extrabold uppercase px-1.5 py-0.2 rounded shrink-0 ${
                  s.status === 'completed' ? 'bg-emerald-100 text-emerald-800' :
                  s.status === 'running' ? 'bg-blue-100 text-blue-800 animate-pulse' :
                  s.status === 'error' ? 'bg-rose-100 text-rose-800' : 'bg-surface-container text-on-surface-variant'
                }`}>
                  {String(s.status || '')}
                </span>
              </div>
            );
          })
        ) : ticket.isResolvedByClaude || ticket.agentReasoningText ? (
          <>
            <div className="flex items-start gap-2"><span className="text-on-surface shrink-0 font-bold">Ingest</span><span>Ticket Ingestion Agent received request {String(ticket.id || '')}</span></div>
            <div className="flex items-start gap-2"><span className="text-on-surface shrink-0 font-bold">Reasoner</span><span className="text-secondary font-bold">AI Reasoner evaluated and executed resolution</span></div>
            <div className="flex items-start gap-2"><span className="text-on-surface shrink-0 font-bold">Salesforce</span><span className="text-on-surface font-extrabold">Salesforce Sync created record {String(liveRun?.salesforce_id || ticket.sfdcCaseId || '')}</span></div>
            <div className="flex items-start gap-2"><span className="text-on-surface shrink-0 font-bold">Jira Sync</span><span>Jira comment and ticket status synchronized</span></div>
          </>
        ) : (
          <div className="flex items-center gap-2 text-on-surface-variant italic py-3">
            <span className="material-symbols-outlined text-sm text-secondary">pending</span>
            <span>No live execution run yet. Click "Run AI Agent" above to start live reasoning &amp; audit inspection.</span>
          </div>
        )}
      </div>
    </div>
  );
}
