import React from 'react';

export function SpecialistProfilePage() {
  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200">
      {/* Title */}
      <div className="flex flex-col space-y-1 bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs">
        <h1 className="text-2xl lg:text-3xl font-extrabold text-on-surface tracking-tight">
          System Governance &amp; Reviewer Context
        </h1>
        <p className="text-sm font-normal text-on-surface-variant">
          Operational role governance, active policy reviewer configuration, and Tier-2 escalation identity context.
        </p>
      </div>

      {/* Profile Card */}
      <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col md:flex-row items-start md:items-center gap-6">
        <div className="w-20 h-20 rounded-xl bg-secondary/15 flex items-center justify-center text-secondary border border-secondary/30 shadow-xs shrink-0">
          <span className="material-symbols-outlined text-4xl">admin_panel_settings</span>
        </div>

        <div className="space-y-2 flex-1 min-w-0">
          <div className="flex items-center gap-3 flex-wrap">
            <h2 className="text-xl font-bold text-on-surface">Authenticated Tier-2 Reviewer Context</h2>
            <span className="px-2.5 py-0.5 rounded-lg bg-secondary/15 text-secondary font-mono text-xs font-bold border border-secondary/30">
              Active Context: L2_Engineer
            </span>
          </div>
          <p className="font-mono text-xs text-secondary font-bold">
            Policy Enforcement &amp; Human Approval Gate
          </p>
          <p className="text-xs text-on-surface-variant leading-relaxed">
            Authorized to review and approve complex DDL mutations, high-effort field creations, and sensitive enterprise entitlement updates evaluated by policy engine.
          </p>
        </div>
      </div>

      {/* Governance Principles */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between">
          <div className="flex items-center justify-between pb-2">
            <span className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Tier-1 Operations</span>
            <span className="material-symbols-outlined text-lg text-secondary">bolt</span>
          </div>
          <div className="text-sm font-bold text-on-surface pt-2">Autonomous Execution</div>
          <p className="text-xs text-on-surface-variant pt-1">Standard case ingestion and pre-approved runbooks execute autonomously with post-write verification.</p>
        </div>

        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between">
          <div className="flex items-center justify-between pb-2">
            <span className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Tier-2 Operations</span>
            <span className="material-symbols-outlined text-lg text-error">gavel</span>
          </div>
          <div className="text-sm font-bold text-on-surface pt-2">Approval Required</div>
          <p className="text-xs text-on-surface-variant pt-1">DDL schema alterations, multi-object bulk ops, and sensitive permission set assignments require human review.</p>
        </div>

        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between">
          <div className="flex items-center justify-between pb-2">
            <span className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Audit Verification</span>
            <span className="material-symbols-outlined text-lg text-secondary">verified</span>
          </div>
          <div className="text-sm font-bold text-on-surface pt-2">Readback &amp; Hash Binding</div>
          <p className="text-xs text-on-surface-variant pt-1">All execution plans are bound by cryptographic hash and verified against live Salesforce SObjects prior to issue resolution.</p>
        </div>
      </div>
    </div>
  );
}
