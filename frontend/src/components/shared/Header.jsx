import React from 'react';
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
            className="h-8 w-8 flex items-center justify-center rounded-lg hover:bg-surface-container text-on-surface-variant hover:text-on-surface transition-all shrink-0 cursor-pointer"
            title="Show sidebar"
            type="button"
          >
            <span className="material-symbols-outlined text-xl">side_navigation</span>
          </button>
        )}

        <div className="flex-1 relative flex items-center">
          <span className="material-symbols-outlined absolute left-space-md text-on-surface-variant text-base pointer-events-none">search</span>
          <input
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="w-full h-9 pl-9 pr-8 bg-surface-container-low text-on-surface placeholder:text-on-surface-variant font-body-sm text-body-sm rounded outline-none ring-0 focus:bg-surface-container focus:ring-1 focus:ring-secondary transition-all"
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
              ✕
            </button>
          )}
        </div>
      </div>

      {/* Control Buttons */}
      <div className="flex items-center gap-space-md">
        {/* Live Systems Indicator */}
        <div className="flex items-center gap-space-xs px-2.5 py-1 rounded-full bg-surface-container text-on-surface font-label-xs text-label-xs font-semibold shadow-2xs border border-outline-variant/30">
          <span className="relative flex h-2 w-2">
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-secondary opacity-75"></span>
            <span className="relative inline-flex rounded-full h-2 w-2 bg-secondary"></span>
          </span>
          <span>Live Dashboard</span>
        </div>

        {/* Redesigned Notification Bell with Dropdown */}
        <NotificationBell />
      </div>
    </header>
  );
}
