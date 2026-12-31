import React from 'react';
import { Search, PanelLeft, X } from 'lucide-react';
import { useSearch } from '../../context/SearchContext';
import { NotificationBell } from './NotificationBell';

export function Header({ onSimulateInflux, isSidebarOpen, toggleSidebar }) {
  const { searchTerm, setSearchTerm } = useSearch();

  return (
    <header className={`fixed top-0 right-0 h-16 bg-surface-container-lowest/90 backdrop-blur-xl z-40 shadow-[0_1px_8px_rgba(0,0,0,0.04)] flex items-center justify-between px-6 gap-space-lg border-b border-outline-variant/20 transition-all duration-300 ease-in-out ${isSidebarOpen ? 'left-64' : 'left-0'
      }`}>
      {/* Left side: Show Sidebar Toggle (when collapsed) & Search Input */}
      <div className="flex items-center gap-3 flex-1 max-w-xl">
        {!isSidebarOpen && (
          <button
            onClick={toggleSidebar}
            className="h-8 w-8 flex items-center justify-center rounded-lg hover:bg-slate-100 text-slate-500 hover:text-slate-800 transition-all shrink-0 cursor-pointer"
            title="Show sidebar"
            type="button"
          >
            <PanelLeft className="w-4 h-4" />
          </button>
        )}

        <div className="flex-1 relative flex items-center">
          <Search className="w-4 h-4 absolute left-3 text-slate-400 pointer-events-none" />
          <input
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="w-full h-9 pl-9 pr-8 bg-slate-50 text-slate-900 placeholder:text-slate-400 text-xs rounded-xl border border-slate-200/70 outline-none focus:bg-white focus:border-purple-500 focus:ring-1 focus:ring-purple-500 transition-all"
            placeholder="Search Jira tickets (e.g. KAN-5, SAM1-1), summaries, Salesforce IDs..."
            type="text"
          />
          {searchTerm && (
            <button
              onClick={() => setSearchTerm('')}
              className="absolute right-3 text-xs text-on-surface-variant hover:text-on-surface font-bold cursor-pointer"
              title="Clear search"
              type="button"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Control Buttons & Telemetry Indicator */}
      <div className="flex items-center gap-3">
        {/* Live Systems Indicator */}
        <div className="flex items-center gap-1.5 px-3 py-1 rounded-full bg-purple-50 text-purple-700 text-xs font-semibold border border-purple-200/60 shadow-2xs">
          <span className="relative flex h-2 w-2">
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-purple-500 opacity-75"></span>
            <span className="relative inline-flex rounded-full h-2 w-2 bg-purple-600"></span>
          </span>
          <span>Live Workspace</span>
        </div>

        {/* Redesigned Notification Bell with Dropdown */}
        <NotificationBell />
      </div>
    </header>
  );
}
