import React, { useState, useMemo } from 'react';
import { normaliseGuidance } from '../../utils/guidanceUtils';

export function ResolutionGuidanceCard({ guidance, ticket, loading, onClose }) {
  const [showEngineers, setShowEngineers] = useState(false);
  const [showSimilarModal, setShowSimilarModal] = useState(false);
  const [feedbackGiven, setFeedbackGiven] = useState(null); // 'yes' | 'no' | null

  const data = useMemo(() => {
    return normaliseGuidance(guidance, ticket);
  }, [guidance, ticket]);

  if (loading) {
    return (
      <div className="bg-white p-6 rounded-2xl border border-gray-200/90 shadow-xs animate-pulse space-y-4">
        <div className="h-6 w-48 bg-gray-200 rounded"></div>
        <div className="h-4 w-72 bg-gray-100 rounded"></div>
        <div className="h-16 bg-amber-50 rounded-lg"></div>
        <div className="space-y-2 pt-2">
          <div className="h-4 w-32 bg-gray-200 rounded"></div>
          <div className="h-12 bg-gray-100 rounded-lg"></div>
        </div>
      </div>
    );
  }

  if (!data) return null;

  return (
    <div className="bg-white rounded-2xl border border-gray-200/90 shadow-xs p-6 sm:p-7 space-y-6 text-gray-900 transition-all">
      {/* 1. Header & Subtitle */}
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-gray-900 tracking-tight">
            Solution Guide
          </h2>
          <p className="text-xs text-gray-500 font-normal leading-relaxed mt-1">
            {data.subtitle}
          </p>
        </div>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            className="text-xs text-gray-400 hover:text-gray-700 font-semibold cursor-pointer shrink-0 pt-1 flex items-center gap-1"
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

      {/* 3. What will happen */}
      {data.steps.length > 0 && (
        <div className="space-y-3">
          <h3 className="text-sm font-bold text-gray-900">
            What will happen
          </h3>
          <div className="space-y-3">
            {data.steps.map((step, idx) => (
              <div key={idx} className="flex items-start gap-3">
                <span className="h-6 w-6 rounded-full bg-blue-100 text-blue-700 font-bold text-xs flex items-center justify-center shrink-0 mt-0.5 select-none">
                  {idx + 1}
                </span>
                <div className="min-w-0">
                  <h4 className="text-sm font-bold text-gray-900 leading-snug">
                    {step.title}
                  </h4>
                  {step.description && (
                    <p className="text-xs text-gray-600 mt-0.5 leading-relaxed">
                      {step.description}
                    </p>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 4. What you need to know (3 Columns) */}
      <div className="space-y-3">
        <h3 className="text-sm font-bold text-gray-900">
          What you need to know
        </h3>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6 pt-1 pb-4 border-b border-gray-100">
          {/* Who approves */}
          <div>
            <span className="text-xs text-gray-400 font-normal block">
              Who approves
            </span>
            <span className="text-sm font-bold text-gray-900 mt-1 block">
              {data.approver.value}
            </span>
            <span className="text-xs text-gray-500 mt-0.5 block leading-normal">
              {data.approver.sub}
            </span>
          </div>

          {/* How long the agent needs */}
          <div>
            <span className="text-xs text-gray-400 font-normal block">
              How long the agent needs
            </span>
            <span className="text-sm font-bold text-gray-900 mt-1 block">
              {data.agentTime.value}
            </span>
            <span className="text-xs text-gray-500 mt-0.5 block leading-normal">
              {data.agentTime.sub}
            </span>
          </div>

          {/* How long it usually takes by hand */}
          <div>
            <span className="text-xs text-gray-400 font-normal block">
              How long it usually takes by hand
            </span>
            <span className="text-sm font-bold text-gray-900 mt-1 block">
              {data.humanTime.value}
            </span>
            <span className="text-xs text-gray-500 mt-0.5 block leading-relaxed">
              {data.humanTime.sub}
            </span>
          </div>
        </div>
      </div>

      {/* 5. What the agent will use */}
      {data.systems.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-sm font-bold text-gray-900">
            What the agent will use
          </h3>
          <div className="space-y-1.5 text-xs text-gray-700">
            {data.systems.map((sys, idx) => (
              <p key={idx} className="leading-relaxed">
                <strong className="text-gray-900 font-bold">{sys.system}:</strong>{' '}
                <span>{sys.description}</span>{' '}
                <span
                  className={
                    sys.actionType === 'safe'
                      ? 'text-emerald-700 font-semibold'
                      : 'text-amber-700 font-semibold'
                  }
                >
                  {sys.actionText}
                </span>
              </p>
            ))}
          </div>
        </div>
      )}

      {/* 6. Footer: Similar tickets link, Feedback & For Engineers */}
      <div className="pt-2 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
          {/* Similar Tickets Link */}
          {data.similarTickets && data.similarTickets.length > 0 ? (
            <button
              type="button"
              onClick={() => setShowSimilarModal(prev => !prev)}
              className="text-xs font-semibold text-blue-600 hover:underline cursor-pointer"
            >
              {showSimilarModal ? 'Hide similar tickets' : `See the ${data.similarTickets.length} similar tickets`}
            </button>
          ) : (
            <span className="text-xs text-gray-400">Standard guidance applied</span>
          )}

          {/* Was this helpful? */}
          <div className="flex items-center gap-2 text-xs text-gray-500">
            {feedbackGiven ? (
              <span className="text-emerald-600 font-semibold flex items-center gap-1 animate-in fade-in">
                <span className="material-symbols-outlined text-sm">check</span>
                Thank you for your feedback!
              </span>
            ) : (
              <>
                <span>Was this helpful?</span>
                <button
                  type="button"
                  onClick={() => setFeedbackGiven('yes')}
                  className="px-2.5 py-0.5 rounded border border-gray-200 text-gray-700 hover:bg-gray-100 font-medium cursor-pointer"
                >
                  Yes
                </button>
                <button
                  type="button"
                  onClick={() => setFeedbackGiven('no')}
                  className="px-2.5 py-0.5 rounded border border-gray-200 text-gray-700 hover:bg-gray-100 font-medium cursor-pointer"
                >
                  No
                </button>
              </>
            )}
          </div>
        </div>

        {/* Similar Tickets Expandable Drawer */}
        {showSimilarModal && data.similarTickets.length > 0 && (
          <div className="p-4 rounded-xl bg-gray-50 border border-gray-200/80 space-y-2.5 animate-in fade-in duration-150">
            <span className="text-xs font-bold text-gray-900 block">
              Similar Past Tickets
            </span>
            <div className="space-y-2">
              {data.similarTickets.map((sim, idx) => (
                <div
                  key={idx}
                  className="p-3 rounded-lg bg-white border border-gray-200 text-xs space-y-1 shadow-2xs"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-bold text-blue-600">{sim.key}</span>
                    {sim.turnaround_days != null && (
                      <span className="text-[11px] text-gray-500 font-medium">
                        Resolved in {sim.turnaround_days} days
                      </span>
                    )}
                  </div>
                  <p className="font-medium text-gray-900">{sim.summary}</p>
                  {sim.resolution && (
                    <p className="text-[11px] text-gray-500 font-mono bg-gray-50 p-1.5 rounded">
                      RCA: {sim.resolution}
                    </p>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Collapsible: For Engineers */}
        <div className="pt-1">
          <button
            type="button"
            onClick={() => setShowEngineers(prev => !prev)}
            className="text-[11px] text-gray-400 hover:text-gray-700 flex items-center gap-1 cursor-pointer font-medium"
          >
            <span>{showEngineers ? '▾' : '▸'}</span>
            <span>For engineers: tool names, roles and the numbers behind these estimates</span>
          </button>

          {showEngineers && (
            <div className="mt-2.5 p-3.5 rounded-lg bg-gray-900 text-gray-100 font-mono text-[11px] space-y-2 animate-in fade-in duration-150">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <div>
                  <span className="text-gray-400 block text-[10px] uppercase">Playbook ID</span>
                  <span className="text-blue-400 font-bold">{data.rawTechnical.playbookId} (v{data.rawTechnical.version})</span>
                </div>
                <div>
                  <span className="text-gray-400 block text-[10px] uppercase">Governance Tier</span>
                  <span className="text-amber-400 font-bold">{data.rawTechnical.governanceTier}</span>
                </div>
              </div>

              <div>
                <span className="text-gray-400 block text-[10px] uppercase">Approver Roles (Raw)</span>
                <span className="text-purple-300">{data.rawTechnical.approverRoles.join(', ')}</span>
              </div>

              <div>
                <span className="text-gray-400 block text-[10px] uppercase">Tools Required (Raw)</span>
                <span className="text-emerald-300">
                  {data.rawTechnical.tools.length > 0 ? data.rawTechnical.tools.join(', ') : 'None'}
                </span>
              </div>

              <div className="pt-1 border-t border-gray-800 text-gray-400 text-[10px]">
                Historical Baseline: n={data.rawTechnical.sampleSize} | Median={data.rawTechnical.medianTurnaroundDays || 'N/A'}d | IQR={data.rawTechnical.iqr25 || 'N/A'}d – {data.rawTechnical.iqr75 || 'N/A'}d | Confidence={data.rawTechnical.confidence}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

