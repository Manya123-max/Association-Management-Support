import React from 'react';

export function WorkflowBriefTracker({ isExecuting, activeAgentStep, isResolved, workflowSteps }) {
  return (
    <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
      <div className="flex items-center justify-between border-b border-outline-variant/20 pb-3">
        <span className="text-base font-bold text-on-surface flex items-center gap-2">
          <span className="material-symbols-outlined text-secondary text-lg">smart_toy</span>AI Agent Workflow Brief
        </span>
        {isExecuting ? (
          <span className="inline-flex items-center gap-1.5 px-3 py-0.5 rounded-full bg-blue-100 text-blue-900 border border-blue-300 text-xs font-bold animate-pulse">
            <span className="w-2 h-2 rounded-full bg-blue-600 animate-ping"></span>
            Active Step {activeAgentStep} of 4
          </span>
        ) : isResolved ? (
          <span className="inline-flex items-center gap-1.5 px-3 py-0.5 rounded-full bg-emerald-100 text-emerald-900 border border-emerald-300 text-xs font-bold">
            <span className="material-symbols-outlined text-sm text-emerald-700">check_circle</span>
            Workflow Completed
          </span>
        ) : (
          <span className="inline-flex items-center gap-1.5 px-3 py-0.5 rounded-full bg-surface-container text-on-surface-variant text-xs font-semibold">
            Ready to Run
          </span>
        )}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-4 gap-2 md:gap-0 rounded-xl overflow-hidden border border-outline-variant/20 bg-surface-container-low">
        {workflowSteps.map((st, idx) => {
          const isCompleted = st.status === 'completed';
          const isActive = st.status === 'active';

          let clipPathStyle = 'polygon(0% 0%, calc(100% - 16px) 0%, 100% 50%, calc(100% - 16px) 100%, 0% 100%, 16px 50%)';
          if (idx === 0) {
            clipPathStyle = 'polygon(0% 0%, calc(100% - 16px) 0%, 100% 50%, calc(100% - 16px) 100%, 0% 100%)';
          } else if (idx === workflowSteps.length - 1) {
            clipPathStyle = 'polygon(0% 0%, 100% 0%, 100% 100%, 0% 100%, 16px 50%)';
          }

          return (
            <div
              key={idx}
              style={{ clipPath: typeof window !== 'undefined' && window.innerWidth >= 768 ? clipPathStyle : undefined }}
              className={`relative px-5 py-3.5 flex flex-col justify-center gap-1 transition-all duration-300 ${
                idx > 0 ? 'md:-ml-3.5' : ''
              } ${
                isCompleted
                  ? 'bg-emerald-600 text-white shadow-inner'
                  : isActive
                  ? 'bg-blue-600 text-white shadow-md ring-2 ring-blue-400/50'
                  : 'bg-surface-container-low text-on-surface'
              }`}
            >
              <div className="flex items-center gap-2 min-w-0">
                {isCompleted ? (
                  <span className="w-5 h-5 rounded-full bg-white text-emerald-700 flex items-center justify-center font-black text-xs shrink-0 shadow-xs">
                    ✓
                  </span>
                ) : isActive ? (
                  <span className="w-5 h-5 rounded-full bg-white text-blue-700 flex items-center justify-center font-extrabold text-xs shrink-0 animate-pulse">
                    {st.num}
                  </span>
                ) : (
                  <span className="w-5 h-5 rounded-full bg-outline-variant/30 text-on-surface-variant flex items-center justify-center font-bold text-xs shrink-0">
                    {st.num}
                  </span>
                )}

                <span className={`text-xs font-black uppercase tracking-wide truncate ${
                  isCompleted || isActive ? 'text-white' : 'text-on-surface'
                }`}>
                  {st.title}
                </span>
              </div>

              <p className={`text-[11px] font-medium leading-tight pl-7 ${
                isCompleted
                  ? 'text-emerald-50'
                  : isActive
                  ? 'text-blue-100'
                  : 'text-on-surface-variant'
              }`}>
                {st.desc}
              </p>
            </div>
          );
        })}
      </div>
    </div>
  );
}
