import React, { useState, useEffect, useMemo } from 'react';
import { normaliseManualGuide } from '../../utils/guidanceUtils';

export function ResolutionGuidanceCard({
  guidance,
  ticket,
  loading,
  onClose,
  onExecuteAgent,
  onOpenPasswordModal,
  isExecuting = false
}) {
  const [completedSteps, setCompletedSteps] = useState({});
  const [showSimilarModal, setShowSimilarModal] = useState(false);
  const [feedbackGiven, setFeedbackGiven] = useState(null); // 'yes' | 'no' | null

  // Check if current ticket is password reset
  const isPasswordReset = useMemo(() => {
    const text = `${ticket?.title || ''} ${ticket?.summary || ''} ${ticket?.id || ''} ${ticket?.description || ''}`.toLowerCase();
    return text.includes('password') || text.includes('pwd');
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

      {/* 4. Steps (Numbered Checkboxes) */}
      <div className="space-y-3">
        <h3 className="text-sm font-bold text-gray-900">
          Steps
        </h3>

        {data.noManual ? (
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
                        {isPasswordReset ? (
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

      {/* 6. Would you rather not do it by hand? Box */}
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
        {onExecuteAgent && (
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
        )}
      </div>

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
