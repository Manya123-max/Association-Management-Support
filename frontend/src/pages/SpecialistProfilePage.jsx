import React from 'react';

export function SpecialistProfilePage() {
  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200">
      {/* Title */}
      <div className="flex flex-col space-y-1 bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs">
        <h1 className="text-2xl lg:text-3xl font-extrabold text-on-surface tracking-tight">
          Support Specialist Profile & Headshot Showcase
        </h1>
        <p className="text-sm font-normal text-on-surface-variant">
          Operational profile, queue assignments, human-in-the-loop oversight stats, and high-resolution avatar assets.
        </p>
      </div>

      {/* Profile Card */}
      <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col md:flex-row items-start md:items-center gap-6">
        <img
          src="https://images.unsplash.com/photo-1534528741775-53994a69daeb?w=400&auto=format&fit=crop&q=80"
          alt="Alex Chen Specialist Headshot"
          className="w-28 h-28 rounded-xl object-cover border-2 border-outline-variant/30 shadow-xs"
          onError={(e) => {
            e.target.onerror = null;
            e.target.src = "https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?w=400&auto=format&fit=crop&q=80";
          }}
        />

        <div className="space-y-2 flex-1 min-w-0">
          <div className="flex items-center gap-3 flex-wrap">
            <h2 className="text-xl font-bold text-on-surface">Alex Chen</h2>
            <span className="px-2.5 py-0.5 rounded-lg bg-secondary-fixed text-on-secondary-fixed font-mono text-xs font-bold">
              Active Shift: 08:00 - 17:00 EST
            </span>
          </div>
          <p className="font-mono text-xs text-secondary font-bold">
            Tier-3 Autonomous AI Support Engineer & SRE Specialist
          </p>
          <p className="text-xs text-on-surface-variant leading-relaxed">
            Responsible for approving critical agent patches, supervising automated K8s rollbacks, and verifying Salesforce Service Cloud data sync integrity.
          </p>
        </div>
      </div>

      {/* Oversight Performance Statistics */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between">
          <span className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Assigned Queues</span>
          <div className="text-xl font-extrabold text-on-surface pt-2">P1/P2 Critical</div>
        </div>

        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between">
          <span className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Agent Approvals</span>
          <div className="text-xl font-extrabold text-secondary pt-2">142 Approved</div>
        </div>

        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between">
          <span className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Avg Signoff Time</span>
          <div className="text-xl font-extrabold text-on-surface pt-2">42 seconds</div>
        </div>

        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between">
          <span className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Target Met</span>
          <div className="text-xl font-extrabold text-secondary pt-2">99.8%</div>
        </div>
      </div>
    </div>
  );
}

