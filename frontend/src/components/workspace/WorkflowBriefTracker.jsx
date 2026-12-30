import React from 'react';
import { GitBranch, Check } from 'lucide-react';

export function WorkflowBriefTracker({ isExecuting, activeAgentStep, isResolved, workflowSteps }) {
  return (
    <section className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-4 font-poppins">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <GitBranch className="w-[18px] h-[18px] text-rn-ink" aria-hidden="true" />
          <h2 className="text-[15px] font-semibold text-rn-ink">AI Agent Workflow Brief</h2>
        </div>

        {isExecuting ? (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-rn-info-bg text-rn-info-text border border-rn-info-border text-[12px] font-medium">
            <span className="w-2 h-2 rounded-full bg-rn-info animate-ping" />
            Active Step {activeAgentStep} of 4
          </span>
        ) : isResolved ? (
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-rn-success-bg text-rn-success-text border border-rn-success-border text-[12px] font-medium">
            Workflow Completed
          </span>
        ) : null}
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
        {workflowSteps.map((st, idx) => {
          const isCompleted = st.status === 'completed';
          const isActive = st.status === 'active';
          const isSpecialist = idx === 2;

          return (
            <div
              key={idx}
              className={`p-3 rounded-lg border flex items-start gap-2.5 transition-colors ${
                isCompleted
                  ? 'bg-rn-success-bg/50 border-rn-success-border'
                  : isActive
                  ? 'bg-rn-primary-container/60 border-rn-primary-border'
                  : 'bg-rn-surface-muted border-rn-border'
              }`}
            >
              <span
                className={`w-6 h-6 rounded-full border flex items-center justify-center shrink-0 text-[12px] font-medium tabular-nums ${
                  isCompleted
                    ? 'bg-rn-success-bg border-rn-success-border text-rn-success-text'
                    : isActive || isSpecialist
                    ? 'bg-rn-primary-container border-rn-primary-border text-rn-on-primary-container'
                    : 'bg-rn-surface border-rn-border text-rn-ink'
                }`}
              >
                {isCompleted ? <Check className="w-3.5 h-3.5" aria-hidden="true" /> : st.num}
              </span>

              <div className="min-w-0">
                <p className="text-[12px] font-medium text-rn-ink uppercase tracking-[0.2px] truncate">
                  {st.title}
                </p>
                <p className="text-[13px] text-rn-ink-variant leading-[18px] mt-0.5">
                  {st.desc}
                </p>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
