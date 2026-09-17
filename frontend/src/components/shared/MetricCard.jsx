import React from 'react';

export function MetricCard({ title, value, badgeText, badgeColor = "default", footerText, accentColor }) {
  let badgeStyle = "bg-surface-container-high text-on-surface-variant";
  if (badgeColor === "error") badgeStyle = "bg-error-container text-on-error-container font-semibold";
  if (badgeColor === "secondary") badgeStyle = "bg-secondary-fixed text-on-secondary-fixed font-semibold";

  return (
    <div className="p-space-lg rounded bg-surface-container-lowest shadow-sm flex flex-col justify-between relative overflow-hidden group hover:shadow-md transition-all border border-slate-200/60">
      {accentColor && <div className={`absolute top-0 left-0 right-0 h-1 ${accentColor}`}></div>}
      <div className="flex items-center justify-between">
        <span className="font-jetbrainsMono text-[10px] text-on-surface-variant uppercase tracking-wider font-medium">{title}</span>
        {badgeText && (
          <span className={`px-1.5 py-0.5 rounded font-jetbrainsMono text-[10px] ${badgeStyle}`}>
            {badgeText}
          </span>
        )}
      </div>
      <div className="my-space-xs flex items-baseline justify-between">
        <span className={`font-geist text-[28px] font-semibold tracking-tight ${accentColor === 'bg-error' ? 'text-error' : accentColor === 'bg-secondary' ? 'text-secondary' : 'text-on-surface'}`}>
          {value}
        </span>
      </div>
      {footerText && (
        <div className="flex items-center gap-1 font-jetbrainsMono text-[11px] text-on-surface-variant truncate">
          {footerText}
        </div>
      )}
    </div>
  );
}
