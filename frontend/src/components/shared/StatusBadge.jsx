import React from 'react';

export function StatusBadge({ status, severity }) {
  if (severity) {
    switch (severity) {
      case "P1":
      case "Critical":
      case "CRITICAL":
        return (
          <span className="inline-flex items-center h-[22px] px-2 rounded font-label-sm text-label-sm font-semibold bg-[#FFF1F2] text-[#BE123C] border border-[#FECDD3]">
            <span className="w-1.5 h-1.5 rounded-full bg-[#BE123C] mr-1.5 animate-pulse"></span>
            CRITICAL
          </span>
        );
      case "P2":
      case "High":
      case "HIGH":
        return (
          <span className="inline-flex items-center h-[22px] px-2 rounded font-label-sm text-label-sm font-semibold bg-[#FFFBEB] text-[#B45309] border border-[#FDE68A]">
            <span className="w-1.5 h-1.5 rounded-full bg-[#B45309] mr-1.5"></span>
            HIGH
          </span>
        );
      case "P3":
      case "Medium":
      case "MEDIUM":
        return (
          <span className="inline-flex items-center h-[22px] px-2 rounded font-label-sm text-label-sm font-semibold bg-[#EFF6FF] text-[#1D4ED8] border border-[#BFDBFE]">
            MEDIUM
          </span>
        );
      case "P4":
      case "Low":
      case "LOW":
      default:
        return (
          <span className="inline-flex items-center h-[22px] px-2 rounded font-label-sm text-label-sm font-medium bg-[#F8FAFC] text-[#475569] border border-[#E2E8F0]">
            LOW
          </span>
        );
    }
  }

  switch (status) {
    case "In Progress":
    case "Live Loop":
      return (
        <span className="inline-flex items-center h-[22px] px-2 rounded-full font-label-sm text-label-sm font-semibold bg-[#EEF2FF] text-[#4F46E5] border border-[#C7D2FE]">
          <span className="w-1.5 h-1.5 rounded-full bg-[#4F46E5] mr-1.5 animate-pulse"></span>
          {status}
        </span>
      );
    case "Awaiting Approval":
      return (
        <span className="inline-flex items-center h-[22px] px-2 rounded font-label-sm text-label-sm font-semibold bg-amber-100 text-amber-900 border border-amber-300">
          <span className="w-1.5 h-1.5 rounded-full bg-amber-600 mr-1.5 animate-ping"></span>
          APPROVAL REQ
        </span>
      );
    case "Resolved":
    case "Success":
    case "Online":
    case "Connected":
      return (
        <span className="inline-flex items-center h-[22px] px-2 rounded font-label-sm text-label-sm font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 mr-1.5"></span>
          {status}
        </span>
      );
    case "Analyzing":
      return (
        <span className="inline-flex items-center h-[22px] px-2 rounded font-label-sm text-label-sm font-medium bg-purple-50 text-purple-700 border border-purple-200">
          <span className="material-symbols-outlined text-[12px] animate-spin mr-1">sync</span>
          ANALYZING
        </span>
      );
    default:
      return (
        <span className="inline-flex items-center h-[22px] px-2 rounded font-label-sm text-label-sm font-medium bg-slate-100 text-slate-700 border border-slate-200">
          {status}
        </span>
      );
  }
}
