import React, { useState } from 'react';

export function ResolutionGuidanceCard({ guidance, loading }) {
  const [showAllSteps, setShowAllSteps] = useState(false);
  const [showSimilar, setShowSimilar] = useState(false);

  if (loading) {
    return (
      <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs animate-pulse space-y-3">
        <div className="flex items-center justify-between">
          <div className="h-5 w-44 bg-surface-container rounded"></div>
          <div className="h-5 w-24 bg-surface-container rounded"></div>
        </div>
        <div className="h-14 bg-surface-container-low rounded-lg"></div>
        <div className="h-20 bg-surface-container-low rounded-lg"></div>
      </div>
    );
  }

  if (!guidance) return null;

  const {
    task_category,
    governance_tier,
    playbook_matched,
    playbook,
    summary,
    steps = [],
    tools_required = [],
    permissions_required = {},
    approver_roles = [],
    timing_estimation = {},
    similar_tickets = [],
    confidence_score = 0.90
  } = guidance;

  const humanEst = timing_estimation?.human_turnaround_historical || {};
  const agentEst = timing_estimation?.agent_execution_estimate || {};

  const isTier1 = governance_tier?.includes('1');
  const isTier3 = governance_tier?.includes('3');

  const tierBadgeStyle = isTier1
    ? "bg-emerald-100 text-emerald-900 border-emerald-300"
    : isTier3
    ? "bg-rose-100 text-rose-950 border-rose-300"
    : "bg-amber-100 text-amber-950 border-amber-300";

  return (
    <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/25 shadow-xs flex flex-col gap-4">
      {/* Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-outline-variant/15 pb-3">
        <div className="flex items-center gap-2">
          <span className="material-symbols-outlined text-secondary text-xl">menu_book</span>
          <div>
            <h3 className="text-sm font-black text-on-surface flex items-center gap-2">
              Resolution Guidance &amp; Playbook
              {playbook_matched && playbook?.playbook_id && (
                <span className="font-mono text-[11px] font-bold text-on-surface-variant bg-surface-container px-2 py-0.5 rounded">
                  {playbook.playbook_id} (v{playbook.version})
                </span>
              )}
            </h3>
            <span className="text-[11px] font-semibold text-on-surface-variant">
              Knowledge-backed operational recommendations
            </span>
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          <span className={`px-2.5 py-0.5 rounded-full text-[11px] font-extrabold border ${tierBadgeStyle}`}>
            {governance_tier || 'Tier 2'}
          </span>
          <span className="px-2 py-0.5 rounded-full bg-blue-50 text-blue-900 border border-blue-200 text-[11px] font-bold">
            {Math.round(confidence_score * 100)}% Match
          </span>
        </div>
      </div>

      {/* Summary Narrative */}
      {summary && (
        <div className="p-3.5 rounded-lg bg-surface-container-low border border-outline-variant/20 text-xs flex items-start gap-2.5">
          <span className="material-symbols-outlined text-primary text-base shrink-0 mt-0.5">info</span>
          <p className="text-on-surface leading-relaxed font-medium">{summary}</p>
        </div>
      )}

      {/* Recommended Steps DAG */}
      {steps.length > 0 && (
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-extrabold uppercase tracking-wider text-on-surface-variant flex items-center gap-1.5">
              <span className="material-symbols-outlined text-xs">account_tree</span>
              Standard Operating Procedure ({steps.length} Steps)
            </span>
            {steps.length > 3 && (
              <button
                onClick={() => setShowAllSteps(!showAllSteps)}
                className="text-[11px] text-primary hover:underline font-bold cursor-pointer"
              >
                {showAllSteps ? "Collapse Steps" : "View All"}
              </button>
            )}
          </div>
          <div className="space-y-1.5">
            {(showAllSteps ? steps : steps.slice(0, 3)).map((step, idx) => (
              <div
                key={idx}
                className="flex items-start gap-2.5 p-2.5 rounded-lg bg-surface-container-lowest border border-outline-variant/15 text-xs text-on-surface font-medium hover:bg-surface-container-low/50 transition-colors"
              >
                <span className="w-5 h-5 rounded-full bg-primary/10 text-primary font-black text-[10px] flex items-center justify-center shrink-0 mt-0.5">
                  {idx + 1}
                </span>
                <span className="leading-snug">{step.replace(/^\d+\.\s*/, '')}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Tools & Permissions Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
        {/* Required Tools */}
        <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col gap-2">
          <span className="text-[10px] font-extrabold uppercase tracking-wider text-on-surface-variant flex items-center gap-1">
            <span className="material-symbols-outlined text-xs">build</span>
            Required Tools ({tools_required.length})
          </span>
          <div className="flex flex-wrap gap-1.5">
            {tools_required.map((tool, idx) => (
              <span
                key={idx}
                className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-mono font-bold border ${
                  tool.mode === 'write'
                    ? 'bg-rose-50 text-rose-900 border-rose-200'
                    : 'bg-surface-container text-on-surface border-outline-variant/30'
                }`}
                title={`Risk Tier ${tool.risk_tier || 1}`}
              >
                <span className="material-symbols-outlined text-[10px]">
                  {tool.mode === 'write' ? 'edit' : 'visibility'}
                </span>
                {tool.name}
              </span>
            ))}
          </div>
        </div>

        {/* Approver Roles & Permissions */}
        <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col gap-2">
          <span className="text-[10px] font-extrabold uppercase tracking-wider text-on-surface-variant flex items-center gap-1">
            <span className="material-symbols-outlined text-xs">badge</span>
            Designated Approver Roles
          </span>
          <div className="flex flex-wrap gap-1.5">
            {approver_roles.length > 0 ? (
              approver_roles.map((role, idx) => (
                <span
                  key={idx}
                  className="px-2 py-0.5 rounded bg-purple-50 text-purple-900 border border-purple-200 font-bold text-[10px]"
                >
                  {role}
                </span>
              ))
            ) : (
              <span className="text-[11px] text-emerald-800 font-semibold flex items-center gap-1">
                <span className="material-symbols-outlined text-xs">check_circle</span>
                Autonomous Execution (No Human Approval Required)
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Turnaround & Duration Comparison Card */}
      <div className="p-3.5 rounded-lg bg-blue-50/60 border border-blue-200/60 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-blue-100 text-blue-800 flex items-center justify-center shrink-0">
            <span className="material-symbols-outlined text-lg">timer</span>
          </div>
          <div>
            <span className="text-[10px] font-bold uppercase tracking-wider text-blue-900 block">
              Autonomous Agent Runtime
            </span>
            <span className="text-sm font-black text-blue-950">
              ~{agentEst?.median_seconds || 22}s
            </span>
            <span className="text-[10px] text-blue-800 block">
              Direct execution once approved
            </span>
          </div>
        </div>

        <div className="hidden sm:block h-8 w-px bg-blue-200"></div>

        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-amber-100 text-amber-800 flex items-center justify-center shrink-0">
            <span className="material-symbols-outlined text-lg">history_toggle_off</span>
          </div>
          <div>
            <span className="text-[10px] font-bold uppercase tracking-wider text-amber-900 block">
              Historical Human Turnaround
            </span>
            <span className="text-sm font-black text-amber-950">
              {humanEst?.median_days != null ? `Median ${humanEst.median_days} days` : "Unknown (n=0)"}
            </span>
            <span className="text-[10px] text-amber-800 block">
              {humanEst?.iqr_25th_percentile_days != null
                ? `IQR: ${humanEst.iqr_25th_percentile_days} – ${humanEst.iqr_75th_percentile_days} days (n=${humanEst.sample_size})`
                : "No historical timestamp baseline"}
            </span>
          </div>
        </div>
      </div>

      {/* Historical Similar Tickets Toggle */}
      {similar_tickets.length > 0 && (
        <div className="border-t border-outline-variant/15 pt-2">
          <button
            onClick={() => setShowSimilar(!showSimilar)}
            className="text-[11px] font-bold text-on-surface-variant hover:text-primary flex items-center gap-1 cursor-pointer"
          >
            <span className="material-symbols-outlined text-xs">
              {showSimilar ? "expand_less" : "expand_more"}
            </span>
            {showSimilar ? "Hide Similar Historical Tickets" : `View Similar Past Tickets (${similar_tickets.length})`}
          </button>

          {showSimilar && (
            <div className="mt-2 space-y-1.5 animate-in fade-in duration-150">
              {similar_tickets.map((sim, idx) => (
                <div
                  key={idx}
                  className="p-2.5 rounded-lg bg-surface-container-low border border-outline-variant/15 text-xs space-y-1"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-bold text-primary text-[11px]">{sim.key}</span>
                    {sim.turnaround_days != null && (
                      <span className="text-[10px] font-semibold text-on-surface-variant">
                        Resolved in {sim.turnaround_days} days
                      </span>
                    )}
                  </div>
                  <p className="font-semibold text-on-surface text-xs">{sim.summary}</p>
                  {sim.resolution && (
                    <p className="text-[11px] text-on-surface-variant font-mono bg-surface-container-lowest p-1.5 rounded">
                      RCA: {sim.resolution}
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

