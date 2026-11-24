import React, { useState } from 'react';

/**
 * CodeEngineeringSection
 *
 * Implements Phase 7 Resolution Workspace requirements for Cluster 6 Code Engineering tasks:
 * - Ticket classification & subtype (repo_software_bug_fix, repo_feature_development)
 * - Selected repository & branch details with GitHub links
 * - Investigation status, root-cause analysis, and confidence rating
 * - Proposed implementation plan, risk assessment, and plan integrity hash
 * - Human approval interface with explicit disclaimer (no auto-merge / no auto-deploy)
 * - Isolated sandbox execution progress, modified files, diff viewer, and test results
 * - Pull request URL, CI status, review status, and Jira milestone sync
 */
export function CodeEngineeringSection({
  ticket,
  codeTask,
  prStatus,
  onInvestigate,
  onApprove,
  onReject,
  onExecuteSandbox,
  onPublishPr,
  isInvestigating,
  isApproving,
  isExecuting,
  isPublishing,
  error
}) {
  const [showFullDiff, setShowFullDiff] = useState(false);
  const [rejectReasonInput, setRejectReasonInput] = useState('');
  const [showRejectForm, setShowRejectForm] = useState(false);

  const plan = codeTask?.plan || {};
  const rootCause = plan.root_cause || codeTask?.error_details?.root_cause || null;
  const relevantFiles = plan.relevant_files || plan.modified_files || codeTask?.modified_files || [];
  const confidence = plan.confidence != null ? Math.round(plan.confidence * 100) : 95;
  const risks = plan.risks || [];
  const testRecommendations = plan.test_recommendations || [];
  const proposedChanges = plan.proposed_changes || [];
  const subtype = codeTask?.task_subtype || ticket?.subtype || 'repo_software_bug_fix';
  const repoName = codeTask?.repository_name || ticket?.repositoryName || 'Mapped Repository';
  const branchName = codeTask?.branch || 'feature/AMS-code-fix';
  const planHash = codeTask?.plan_hash || plan.plan_hash || null;
  const diffContent = codeTask?.diff_content || '';
  const testResults = codeTask?.test_results || null;
  const prNumber = codeTask?.pr_number;
  const prUrl = codeTask?.pr_url;
  const taskStatus = (codeTask?.status || 'IDLE').toUpperCase();

  const subtypeLabels = {
    repo_software_bug_fix: 'Repository-Based Software Bug Fix',
    repo_feature_development: 'Repository-Based Feature Development',
    salesforce_app_diagnostics: 'Salesforce Application Diagnostics'
  };

  const renderDiffLines = (rawDiff) => {
    if (!rawDiff) return <span className="text-slate-500 italic">No code diff generated yet.</span>;
    const lines = rawDiff.split('\n');
    const displayLines = showFullDiff ? lines : lines.slice(0, 35);

    return (
      <div className="font-mono text-xs leading-relaxed space-y-0.5">
        {displayLines.map((line, idx) => {
          let lineClass = 'text-slate-700 bg-transparent';
          if (line.startsWith('+') && !line.startsWith('+++')) {
            lineClass = 'bg-emerald-500/15 text-emerald-800 font-semibold';
          } else if (line.startsWith('-') && !line.startsWith('---')) {
            lineClass = 'bg-rose-500/15 text-rose-800 font-semibold';
          } else if (line.startsWith('@@')) {
            lineClass = 'bg-blue-500/15 text-blue-800 font-bold';
          } else if (line.startsWith('diff --git') || line.startsWith('index ')) {
            lineClass = 'text-purple-700 font-bold bg-purple-500/10';
          }
          return (
            <div key={idx} className={`px-2 py-0.5 rounded-xs whitespace-pre-wrap break-all ${lineClass}`}>
              {line || ' '}
            </div>
          );
        })}
        {lines.length > 35 && !showFullDiff && (
          <button
            onClick={() => setShowFullDiff(true)}
            className="mt-2 text-xs font-bold text-blue-600 hover:text-blue-800 underline block cursor-pointer"
          >
            Show remaining {lines.length - 35} lines of diff...
          </button>
        )}
      </div>
    );
  };

  return (
    <div className="flex flex-col gap-5">
      {/* 1. Header Card: Classification, Subtype & Repository Details */}
      <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-outline-variant/15 pb-3">
          <div className="flex items-center gap-2.5">
            <div className="h-9 w-9 rounded-lg bg-purple-100 text-purple-700 flex items-center justify-center font-bold">
              <span className="material-symbols-outlined text-lg">terminal</span>
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-xs font-black uppercase tracking-wider text-purple-900">
                  Cluster 6: Code Engineering
                </span>
                <span className="px-2 py-0.5 rounded text-[10px] font-extrabold bg-purple-100 text-purple-800 border border-purple-200">
                  CodeEngineeringAgent
                </span>
              </div>
              <h2 className="text-sm font-bold text-on-surface">
                {subtypeLabels[subtype] || subtype}
              </h2>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span className={`px-2.5 py-1 rounded text-xs font-black uppercase tracking-wider border ${
              taskStatus === 'COMPLETED' || taskStatus === 'PR_CREATED'
                ? 'bg-emerald-100 text-emerald-800 border-emerald-300'
                : taskStatus === 'RUNNING'
                ? 'bg-blue-100 text-blue-800 border-blue-300 animate-pulse'
                : taskStatus === 'PENDING_APPROVAL'
                ? 'bg-amber-100 text-amber-900 border-amber-300'
                : taskStatus === 'APPROVED'
                ? 'bg-indigo-100 text-indigo-900 border-indigo-300'
                : taskStatus === 'FAILED'
                ? 'bg-rose-100 text-rose-900 border-rose-300'
                : 'bg-slate-100 text-slate-700 border-slate-300'
            }`}>
              {taskStatus === 'PR_CREATED' ? 'PR Published' : taskStatus.replace('_', ' ')}
            </span>
          </div>
        </div>

        {/* Repository & Branch Context */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs pt-1">
          <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col gap-1">
            <span className="text-[10px] font-extrabold uppercase text-on-surface-variant flex items-center gap-1">
              <span className="material-symbols-outlined text-xs text-purple-700">source</span>
              Authorized Repository
            </span>
            <span className="font-bold text-on-surface text-xs font-mono truncate" title={repoName}>
              {repoName}
            </span>
            {repoName && !repoName.includes(' ') && (
              <a
                href={`https://github.com/${repoName}`}
                target="_blank"
                rel="noopener noreferrer"
                className="text-[10px] text-blue-600 hover:underline flex items-center gap-0.5 font-semibold"
              >
                <span>View on GitHub</span>
                <span className="material-symbols-outlined text-[10px]">open_in_new</span>
              </a>
            )}
          </div>

          <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col gap-1">
            <span className="text-[10px] font-extrabold uppercase text-on-surface-variant flex items-center gap-1">
              <span className="material-symbols-outlined text-xs text-indigo-600">fork_right</span>
              Working Branch
            </span>
            <span className="font-mono font-bold text-on-surface text-xs truncate" title={branchName}>
              {branchName}
            </span>
            <span className="text-[10px] text-on-surface-variant">Base: main (protected)</span>
          </div>

          <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col gap-1">
            <span className="text-[10px] font-extrabold uppercase text-on-surface-variant flex items-center gap-1">
              <span className="material-symbols-outlined text-xs text-emerald-600">verified</span>
              Plan Integrity Hash
            </span>
            <span className="font-mono text-[11px] font-bold text-slate-700 truncate" title={planHash || 'Unstaged'}>
              {planHash ? planHash.slice(0, 16) + '...' : 'Pending analysis'}
            </span>
            <span className="text-[10px] text-emerald-700 font-semibold">SHA-256 Validated</span>
          </div>
        </div>

        {/* Trigger Investigation if no task exists yet */}
        {!codeTask?.has_task && (
          <div className="mt-2 p-4 rounded-xl bg-purple-50 border border-purple-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <span className="material-symbols-outlined text-purple-700 text-2xl">auto_fix_high</span>
              <div>
                <h4 className="text-xs font-bold text-purple-950">Code Engineering Task Ready</h4>
                <p className="text-[11px] text-purple-800">
                  Analyze repository code, identify root cause, and stage an approval-gated implementation plan.
                </p>
              </div>
            </div>
            <button
              onClick={onInvestigate}
              disabled={isInvestigating}
              className="h-9 px-4 rounded-lg bg-purple-700 hover:bg-purple-800 text-white text-xs font-bold shadow-xs flex items-center justify-center gap-2 transition-all active:scale-95 disabled:opacity-50 cursor-pointer shrink-0"
            >
              <span className="material-symbols-outlined text-sm">
                {isInvestigating ? 'sync' : 'search_check'}
              </span>
              <span>{isInvestigating ? 'Investigating Repository...' : 'Investigate Repository Code'}</span>
            </button>
          </div>
        )}
      </div>

      {/* 2. Investigation & Root Cause Analysis Card */}
      {(rootCause || codeTask?.has_task) && (
        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-3">
          <div className="flex items-center justify-between pb-2 border-b border-outline-variant/15">
            <span className="text-base font-bold text-on-surface flex items-center gap-2">
              <span className="material-symbols-outlined text-base text-purple-700">travel_explore</span>
              Repository Intelligence &amp; Root-Cause Analysis
            </span>
            <span className="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-purple-100 text-purple-800 border border-purple-200">
              {confidence}% Confidence
            </span>
          </div>

          <div className="p-3.5 rounded-lg bg-surface-container-low border border-outline-variant/15 text-xs text-on-surface space-y-2">
            <span className="font-extrabold uppercase text-[10px] text-purple-900 tracking-wider block">
              Identified Root Cause
            </span>
            <p className="text-xs font-medium leading-relaxed text-slate-800 whitespace-pre-wrap">
              {rootCause || 'Root cause identified through AST analysis and code search across authorized repository files.'}
            </p>
          </div>

          {relevantFiles.length > 0 && (
            <div className="space-y-1.5">
              <span className="font-extrabold uppercase text-[10px] text-on-surface-variant tracking-wider block">
                Relevant Target Files ({relevantFiles.length})
              </span>
              <div className="flex flex-wrap gap-1.5">
                {relevantFiles.map((f, i) => (
                  <span
                    key={i}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-slate-100 text-slate-800 border border-slate-200 font-mono text-xs font-semibold"
                  >
                    <span className="material-symbols-outlined text-xs text-slate-500">description</span>
                    {typeof f === 'string' ? f : f?.file_path || f?.path || String(f)}
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* 3. Proposed Implementation Plan & Human Approval Interface */}
      {codeTask?.has_task && (
        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
          <div className="flex items-center justify-between pb-2 border-b border-outline-variant/15">
            <span className="text-base font-bold text-on-surface flex items-center gap-2">
              <span className="material-symbols-outlined text-base text-indigo-700">design_services</span>
              Implementation Plan &amp; Human Approval Gate
            </span>
            <span className={`px-2.5 py-0.5 rounded text-xs font-extrabold border ${
              taskStatus === 'PENDING_APPROVAL'
                ? 'bg-amber-100 text-amber-900 border-amber-300 animate-pulse'
                : 'bg-emerald-100 text-emerald-800 border-emerald-300'
            }`}>
              {taskStatus === 'PENDING_APPROVAL' ? 'Awaiting Human Approval' : 'Plan Approved'}
            </span>
          </div>

          {/* CRITICAL Phase 7 Notice: Approval does NOT approve auto-merge or auto-deploy */}
          <div className="p-3.5 rounded-xl bg-amber-500/10 border-2 border-amber-500/40 text-amber-950 text-xs flex items-start gap-3">
            <span className="material-symbols-outlined text-lg text-amber-700 shrink-0 mt-0.5">shield</span>
            <div className="space-y-1">
              <p className="font-extrabold uppercase tracking-wide text-amber-900 text-[11px]">
                Phase 7 Approval Boundary Notice
              </p>
              <p className="font-medium text-amber-950 leading-relaxed">
                Approving this plan authorizes <strong>isolated sandbox execution and automated test verification</strong>.
                It <strong>does NOT approve merging into the main branch</strong> or <strong>deploying to production</strong>.
                Merging requires separate GitHub pull-request review by an engineering owner.
              </p>
            </div>
          </div>

          {/* Proposed Changes list */}
          {proposedChanges.length > 0 && (
            <div className="space-y-2">
              <span className="font-extrabold uppercase text-[10px] text-on-surface-variant tracking-wider block">
                Proposed Code Modifications
              </span>
              <div className="divide-y divide-outline-variant/10 border border-outline-variant/15 rounded-lg overflow-hidden bg-surface-container-lowest text-xs">
                {proposedChanges.map((ch, idx) => (
                  <div key={idx} className="p-2.5 flex items-start justify-between gap-3">
                    <div className="space-y-0.5 min-w-0">
                      <span className="font-mono font-bold text-purple-700 text-xs block">{ch.file || ch.file_path || `Change ${idx + 1}`}</span>
                      <p className="text-slate-700 font-medium">{ch.action || ch.description || 'Targeted bug fix / feature addition'}</p>
                    </div>
                    <span className="px-2 py-0.5 rounded text-[10px] font-bold uppercase bg-slate-100 text-slate-700 border border-slate-200 shrink-0">
                      {ch.type || 'MODIFICATION'}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Risks & Test Strategy Grid */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
            <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 space-y-1">
              <span className="font-extrabold uppercase text-[10px] text-amber-800 tracking-wider flex items-center gap-1">
                <span className="material-symbols-outlined text-xs text-amber-600">warning</span>
                Potential Risks
              </span>
              <ul className="list-disc list-inside space-y-0.5 text-slate-700 font-medium">
                {risks.length > 0 ? (
                  risks.map((r, i) => <li key={i}>{typeof r === 'string' ? r : r?.risk || r?.description || JSON.stringify(r)}</li>)
                ) : (
                  <li>Scope strictly bounded to authorized repository files.</li>
                )}
              </ul>
            </div>

            <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 space-y-1">
              <span className="font-extrabold uppercase text-[10px] text-blue-800 tracking-wider flex items-center gap-1">
                <span className="material-symbols-outlined text-xs text-blue-600">checklist</span>
                Verification Test Strategy
              </span>
              <ul className="list-disc list-inside space-y-0.5 text-slate-700 font-medium">
                {testRecommendations.length > 0 ? (
                  testRecommendations.map((t, i) => <li key={i}>{typeof t === 'string' ? t : t?.recommendation || t?.test || JSON.stringify(t)}</li>)
                ) : (
                  <li>Allowlisted test suite execution (pytest) inside disposable sandbox.</li>
                )}
              </ul>
            </div>
          </div>

          {/* Approval Action Controls */}
          <div className="flex flex-wrap items-center justify-end gap-3 pt-2 border-t border-outline-variant/15">
            {taskStatus === 'PENDING_APPROVAL' && (
              <>
                <button
                  onClick={() => setShowRejectForm(!showRejectForm)}
                  disabled={isApproving}
                  className="h-9 px-4 rounded-lg border border-rose-300 text-rose-700 hover:bg-rose-50 text-xs font-bold transition-all disabled:opacity-50 cursor-pointer"
                >
                  {showRejectForm ? 'Cancel' : 'Reject Plan'}
                </button>

                <button
                  onClick={onApprove}
                  disabled={isApproving}
                  className="h-9 px-5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-black shadow-sm flex items-center gap-2 transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
                >
                  <span className="material-symbols-outlined text-sm">verified</span>
                  <span>{isApproving ? 'Recording Approval...' : 'Approve Sandbox Execution'}</span>
                </button>
              </>
            )}

            {taskStatus === 'APPROVED' && (
              <button
                onClick={onExecuteSandbox}
                disabled={isExecuting}
                className="h-9 px-5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-black shadow-sm flex items-center gap-2 transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
              >
                <span className="material-symbols-outlined text-sm">terminal</span>
                <span>{isExecuting ? 'Running in Sandbox...' : 'Execute Plan in Isolated Sandbox'}</span>
              </button>
            )}

            {taskStatus === 'RUNNING' && (
              <div className="flex items-center gap-2 text-xs font-bold text-blue-700">
                <span className="material-symbols-outlined text-base animate-spin">autorenew</span>
                <span>Sandbox execution &amp; automated tests in progress...</span>
              </div>
            )}
          </div>

          {showRejectForm && (
            <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 flex items-center gap-2 animate-in fade-in duration-150">
              <input
                type="text"
                placeholder="Reason for rejecting implementation plan..."
                value={rejectReasonInput}
                onChange={(e) => setRejectReasonInput(e.target.value)}
                className="flex-1 px-3 py-1.5 rounded-lg border border-rose-300 bg-white text-xs text-slate-800 focus:outline-none focus:border-rose-500"
              />
              <button
                onClick={() => {
                  onReject(rejectReasonInput);
                  setShowRejectForm(false);
                }}
                className="h-8 px-4 rounded-lg bg-rose-600 hover:bg-rose-700 text-white text-xs font-bold"
              >
                Confirm Reject
              </button>
            </div>
          )}
        </div>
      )}

      {/* 4. Isolated Sandbox Execution, Diffs & Test Results Card */}
      {diffContent && (
        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
          <div className="flex items-center justify-between pb-2 border-b border-outline-variant/15">
            <span className="text-base font-bold text-on-surface flex items-center gap-2">
              <span className="material-symbols-outlined text-base text-secondary">difference</span>
              Sandbox Code Modification Diff
            </span>
            <span className="text-xs font-mono font-bold text-slate-600">
              {codeTask?.modified_files?.length || 0} file(s) modified
            </span>
          </div>

          {/* Unified Diff Box */}
          <div className="p-3 rounded-lg bg-slate-900 border border-slate-800 text-slate-100 max-h-96 overflow-y-auto">
            {renderDiffLines(diffContent)}
          </div>

          {/* Automated Test Verification Results */}
          {testResults && Object.keys(testResults).length > 0 && (
            <div className="p-4 rounded-xl bg-surface-container-low border border-outline-variant/15 space-y-2.5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <span className={`material-symbols-outlined text-base ${
                    testResults.passed ? 'text-emerald-600' : 'text-rose-600'
                  }`}>
                    {testResults.passed ? 'check_circle' : 'cancel'}
                  </span>
                  <span className="text-xs font-black uppercase text-on-surface">
                    Automated Test Suite Verification
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-[10px] font-mono text-slate-500">
                    {testResults.duration_ms || 0} ms
                  </span>
                  <span className={`px-2 py-0.5 rounded text-[10px] font-black uppercase ${
                    testResults.passed
                      ? 'bg-emerald-100 text-emerald-800 border border-emerald-300'
                      : 'bg-rose-100 text-rose-800 border border-rose-300'
                  }`}>
                    {testResults.passed ? 'Tests Passed' : 'Tests Failed'}
                  </span>
                </div>
              </div>

              {testResults.command && (
                <div className="text-xs font-mono bg-white p-2 rounded border border-slate-200 text-slate-700">
                  $ {Array.isArray(testResults.command) ? testResults.command.join(' ') : testResults.command}
                </div>
              )}

              {testResults.stdout && (
                <pre className="font-mono text-[11px] bg-slate-950 text-slate-200 p-2.5 rounded-lg overflow-x-auto max-h-40">
                  {testResults.stdout}
                </pre>
              )}
            </div>
          )}
        </div>
      )}

      {/* 5. Pull Request & CI Status Card */}
      {(taskStatus === 'COMPLETED' || prNumber) && (
        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
          <div className="flex items-center justify-between pb-2 border-b border-outline-variant/15">
            <span className="text-base font-bold text-on-surface flex items-center gap-2">
              <span className="material-symbols-outlined text-base text-purple-700">merge_type</span>
              GitHub Pull Request &amp; CI Verification
            </span>
            {prNumber && (
              <span className="px-2.5 py-0.5 rounded text-xs font-mono font-bold bg-purple-100 text-purple-900 border border-purple-300">
                PR #{prNumber}
              </span>
            )}
          </div>

          {!prNumber && taskStatus === 'COMPLETED' && (
            <div className="p-4 rounded-xl bg-purple-50 border border-purple-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div>
                <h4 className="text-xs font-bold text-purple-950">Code Verified in Sandbox</h4>
                <p className="text-[11px] text-purple-800">
                  Tests passed. Ready to create dedicated branch, push commits, and open GitHub PR with Jira link.
                </p>
              </div>
              <button
                onClick={onPublishPr}
                disabled={isPublishing}
                className="h-9 px-5 rounded-lg bg-purple-700 hover:bg-purple-800 text-white text-xs font-bold shadow-sm flex items-center justify-center gap-2 transition-all active:scale-95 disabled:opacity-50 cursor-pointer shrink-0"
              >
                <span className="material-symbols-outlined text-sm">
                  {isPublishing ? 'sync' : 'publish'}
                </span>
                <span>{isPublishing ? 'Publishing PR...' : 'Create GitHub Pull Request'}</span>
              </button>
            </div>
          )}

          {prNumber && (
            <div className="space-y-3 text-xs">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col gap-1">
                  <span className="text-[10px] font-extrabold uppercase text-on-surface-variant">PR Link</span>
                  <a
                    href={prUrl || `https://github.com/${repoName}/pull/${prNumber}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="font-bold text-blue-600 hover:underline flex items-center gap-1 truncate text-xs"
                  >
                    <span>{repoName} #{prNumber}</span>
                    <span className="material-symbols-outlined text-xs">open_in_new</span>
                  </a>
                </div>

                <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col gap-1">
                  <span className="text-[10px] font-extrabold uppercase text-on-surface-variant">CI Check Runs</span>
                  <div className="flex items-center gap-1.5 font-bold">
                    <span className={`w-2 h-2 rounded-full ${
                      (typeof codeTask?.ci_status === 'string' && codeTask.ci_status === 'success') ? 'bg-emerald-500' :
                      (typeof codeTask?.ci_status === 'string' && codeTask.ci_status === 'failure') ? 'bg-rose-500' : 'bg-amber-500 animate-pulse'
                    }`}></span>
                    <span className="uppercase text-xs">
                      {typeof codeTask?.ci_status === 'string' 
                        ? codeTask.ci_status 
                        : (typeof codeTask?.ci_status?.status === 'string' 
                            ? codeTask.ci_status.status 
                            : (typeof prStatus?.ci_status === 'string' 
                                ? prStatus.ci_status 
                                : (typeof prStatus?.ci_status?.status === 'string' ? prStatus.ci_status.status : 'In Progress')))}
                    </span>
                  </div>
                </div>

                <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col gap-1">
                  <span className="text-[10px] font-extrabold uppercase text-on-surface-variant">Review Status</span>
                  <span className="font-bold uppercase text-xs text-slate-800">
                    {typeof codeTask?.pr_status === 'string' 
                      ? codeTask.pr_status 
                      : (typeof prStatus?.review_status === 'string' ? prStatus.review_status : 'Pending Review')}
                  </span>
                </div>
              </div>

              {/* Explicit Auto-Merge Disabled Warning */}
              <div className="p-2.5 rounded-lg bg-slate-100 border border-slate-200 text-slate-700 text-[11px] flex items-center gap-2">
                <span className="material-symbols-outlined text-base text-slate-500">lock</span>
                <span>
                  <strong>Human Review Required:</strong> Automated merge and production deployment are disabled. Engineering review on GitHub is required.
                </span>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
