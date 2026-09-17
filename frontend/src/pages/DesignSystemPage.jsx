import React from 'react';
import { StatusBadge } from '../components/shared/StatusBadge';

export function DesignSystemPage() {
  const colorSwatches = [
    { name: "Canvas Base", hex: "#F8FAFC", usage: "App canvas backdrop" },
    { name: "Surface Container", hex: "#FFFFFF", usage: "Primary card & data surface" },
    { name: "Primary Dark", hex: "#0F172A", usage: "Dominant chrome & text" },
    { name: "Brand Secondary", hex: "#6366F1", usage: "Agent loop accent" },
    { name: "P1 Critical", hex: "#E11D48", usage: "P1 alert state" },
    { name: "P2 High", hex: "#F59E0B", usage: "P2 high severity warning" },
    { name: "Success Emerald", hex: "#10B981", usage: "Verified resolution & sync" },
  ];

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200">
      {/* Header */}
      <div className="flex flex-col space-y-1.5 bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs">
        <span className="inline-flex self-start font-mono text-xs text-secondary bg-surface-container px-2.5 py-0.5 rounded-md font-extrabold uppercase tracking-wider">
          System Token Spec v1.0
        </span>
        <h1 className="text-2xl lg:text-3xl font-extrabold text-on-surface tracking-tight pt-1">
          NexusOps AI Console - Design System Specification
        </h1>
        <p className="text-sm font-normal text-on-surface-variant">
          Engineered for mission-critical enterprise AI operations, incident remediation, and autonomous agent orchestration.
        </p>
      </div>

      {/* Brand & Style Tenets */}
      <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs space-y-4">
        <h2 className="text-base font-bold text-on-surface border-b border-outline-variant/15 pb-2">
          Brand & Visual Architecture Tenets
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
          <div className="p-4 bg-surface-container-low rounded-lg border border-outline-variant/15 space-y-1">
            <strong className="text-on-surface font-bold text-sm block">1. Zero Ambiguity</strong>
            <p className="text-on-surface-variant leading-relaxed">Color exists strictly to communicate state, severity, and workflow transitions. Chrome remains monochromatic slate.</p>
          </div>
          <div className="p-4 bg-surface-container-low rounded-lg border border-outline-variant/15 space-y-1">
            <strong className="text-on-surface font-bold text-sm block">2. Architectural Precision</strong>
            <p className="text-on-surface-variant leading-relaxed">Every structural division relies on hairline borders, exact modular rhythm, and tabular alignment.</p>
          </div>
          <div className="p-4 bg-surface-container-low rounded-lg border border-outline-variant/15 space-y-1">
            <strong className="text-on-surface font-bold text-sm block">3. Cognitive Clarity</strong>
            <p className="text-on-surface-variant leading-relaxed">Under active P1 incidents, visual noise is suppressed so anomalous metrics and manual gates demand resolution.</p>
          </div>
        </div>
      </div>

      {/* Color Palette */}
      <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs space-y-4">
        <h2 className="text-base font-bold text-on-surface border-b border-outline-variant/15 pb-2">
          Foundation Color Spectrum
        </h2>
        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3">
          {colorSwatches.map((c) => (
            <div key={c.name} className="space-y-1.5 font-mono text-xs">
              <div
                className="h-14 rounded-lg border border-outline-variant/20 shadow-xs"
                style={{ backgroundColor: c.hex }}
              ></div>
              <div className="font-bold text-on-surface truncate">{c.name}</div>
              <div className="text-on-surface-variant font-medium">{c.hex}</div>
            </div>
          ))}
        </div>
      </div>

      {/* Status Badges Preview */}
      <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs space-y-4">
        <h2 className="text-base font-bold text-on-surface border-b border-outline-variant/15 pb-2">
          Operational Severity & Status Badges
        </h2>
        <div className="flex flex-wrap items-center gap-3">
          <StatusBadge severity="P1" />
          <StatusBadge severity="P2" />
          <StatusBadge severity="P3" />
          <StatusBadge severity="P4" />
          <StatusBadge status="In Progress" />
          <StatusBadge status="Awaiting Approval" />
          <StatusBadge status="Resolved" />
          <StatusBadge status="Analyzing" />
        </div>
      </div>
    </div>
  );
}

