import React from 'react';
import { FileCheck2, AlertTriangle } from 'lucide-react';
import { formatErrorMessage } from '../../utils/notificationUtils';

export function WorkspaceAuditCard({ liveRun, planData, executionError, ticket, specialistName }) {
  const isFallback = liveRun?.status === 'fallback_to_human';

  return (
    <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-3 font-poppins">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <FileCheck2 className="w-[18px] h-[18px] text-rn-ink" aria-hidden="true" />
          <h2 className="text-[15px] font-semibold text-rn-ink">
            Audit Inspection &amp; Reasoning Trail
          </h2>
        </div>
        {liveRun?.run_id && (
          <span className="text-[12px] font-sourcecode px-2 py-0.5 rounded bg-rn-primary-container text-rn-on-primary-container border border-rn-primary-border">
            Run #{liveRun.run_id}
          </span>
        )}
      </div>

      <div
        className={`p-4 rounded-lg border ${
          isFallback
            ? 'bg-rn-warning-bg border-rn-warning-border'
            : 'bg-rn-surface-muted border-rn-border'
        }`}
      >
        <div className="flex items-center justify-between gap-2 mb-1">
          <p
            className={`text-[12px] font-medium uppercase tracking-[0.2px] ${
              isFallback ? 'text-rn-warning-text' : 'text-rn-primary'
            }`}
          >
            {isFallback ? 'Human Remediation Runbook Required' : 'Reasoning Trail Log'}
          </p>
          {liveRun?.fallback_category && (
            <span className="text-[11px] font-medium px-2 py-0.5 rounded bg-rn-warning-bg text-rn-warning-text border border-rn-warning-border">
              {String(liveRun.fallback_category)}
            </span>
          )}
        </div>

        <div className="text-[13px] text-rn-ink leading-[18px]">
          {liveRun?.human_remediation_guidance?.remediation_steps &&
          Array.isArray(liveRun.human_remediation_guidance.remediation_steps) &&
          liveRun.human_remediation_guidance.remediation_steps.length > 0 ? (
            <div className="space-y-2 pt-1">
              <p>
                {typeof liveRun.human_remediation_guidance.root_cause === 'string'
                  ? liveRun.human_remediation_guidance.root_cause
                  : JSON.stringify(liveRun.human_remediation_guidance.root_cause || '')}
              </p>
              <div className="bg-rn-surface p-3 rounded-lg border border-rn-border space-y-1">
                <span className="text-[11px] font-medium uppercase tracking-wider text-rn-warning-text block">
                  3-Step Resolution Guide:
                </span>
                <ol className="list-decimal list-inside space-y-1 text-[13px] text-rn-ink">
                  {liveRun.human_remediation_guidance.remediation_steps.map((st, i) => (
                    <li key={i}>{typeof st === 'string' ? st : JSON.stringify(st)}</li>
                  ))}
                </ol>
              </div>
            </div>
          ) : liveRun?.tool_used && liveRun?.status === 'completed' ? (
            <span>
              AI Reasoner selected tool:{' '}
              <strong className="font-sourcecode text-rn-primary">
                {typeof liveRun.tool_used === 'object'
                  ? JSON.stringify(liveRun.tool_used)
                  : String(liveRun.tool_used)}
              </strong>
              . Executed on Salesforce org. Created Record ID:{' '}
              <strong className="font-sourcecode text-rn-ink">
                {typeof liveRun.salesforce_id === 'object'
                  ? JSON.stringify(liveRun.salesforce_id)
                  : String(liveRun.salesforce_id || 'Success')}
              </strong>
              .
            </span>
          ) : liveRun?.status === 'awaiting_approval' || planData?.status === 'PENDING_APPROVAL' ? (
            <span>
              AI Reasoner generated plan:{' '}
              <strong className="font-sourcecode text-rn-warning-text">
                {typeof (planData?.plan_summary || liveRun?.tool_used) === 'object'
                  ? JSON.stringify(planData?.plan_summary || liveRun?.tool_used)
                  : String(planData?.plan_summary || liveRun?.tool_used || 'Awaiting Approval')}
              </strong>
              . Execution paused awaiting authorization.
            </span>
          ) : executionError || liveRun?.error || liveRun?.status === 'error' ? (
            <div className="space-y-1.5 text-rn-danger-text">
              <span className="font-medium text-[12px] flex items-center gap-1 uppercase tracking-wider">
                <AlertTriangle className="w-3.5 h-3.5" aria-hidden="true" />
                Execution Blocker Detail
              </span>
              <div className="p-2.5 rounded-lg bg-rn-danger-bg border border-rn-danger-border font-sourcecode text-[12px] whitespace-pre-wrap break-all text-rn-danger-text">
                {formatErrorMessage(
                  executionError || liveRun?.error,
                  'Operation execution encountered a blocker.'
                )}
              </div>
            </div>
          ) : ticket.agentReasoningText ? (
            typeof ticket.agentReasoningText === 'string'
              ? ticket.agentReasoningText
              : JSON.stringify(ticket.agentReasoningText)
          ) : (
            <>
              Awaiting execution. AI Reasoner is prepared to ingest ticket{' '}
              <span className="font-sourcecode text-[12px] font-medium">
                {String(ticket.id || '')}
              </span>{' '}
              and delegate to {specialistName}.
            </>
          )}
        </div>
      </div>

      {liveRun && Array.isArray(liveRun.steps) && liveRun.steps.length > 0 ? (
        <div className="max-h-52 overflow-y-auto space-y-1.5 text-[12px] text-rn-ink-secondary pr-1 pt-1 font-sourcecode">
          {liveRun.steps.map((s, idx) => {
            const timeStr = s.timestamp
              ? new Date(s.timestamp * 1000).toLocaleTimeString()
              : liveRun.started_at
              ? new Date((liveRun.started_at + idx * 1.5) * 1000).toLocaleTimeString()
              : '—';
            return (
              <div
                key={idx}
                className="flex items-start justify-between gap-2 py-1 border-b border-rn-border last:border-0"
              >
                <div className="flex items-start gap-2 min-w-0">
                  <span className="text-rn-ink shrink-0 font-medium">{timeStr}</span>
                  <span
                    className={`truncate ${
                      s.status === 'running' ? 'text-rn-primary font-medium animate-pulse' : 'text-rn-ink'
                    }`}
                  >
                    {typeof s.step === 'string' ? s.step : JSON.stringify(s.step || '')}{' '}
                    {s.detail
                      ? `— ${typeof s.detail === 'string' ? s.detail : JSON.stringify(s.detail)}`
                      : ''}
                  </span>
                </div>
                <span
                  className={`text-[10px] font-medium uppercase px-1.5 py-0.5 rounded shrink-0 ${
                    s.status === 'completed'
                      ? 'bg-rn-success-bg text-rn-success-text'
                      : s.status === 'running'
                      ? 'bg-rn-primary-container text-rn-on-primary-container'
                      : 'bg-rn-surface-muted text-rn-ink-secondary'
                  }`}
                >
                  {typeof s.status === 'string' ? s.status : 'done'}
                </span>
              </div>
            );
          })}
        </div>
      ) : (
        <p className="font-sourcecode text-[12px] text-rn-ink-secondary">
          No live execution run yet. Click &quot;Run AI Agent&quot; above to start live reasoning &amp; audit inspection.
        </p>
      )}
    </div>
  );
}
