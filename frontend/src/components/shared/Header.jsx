import React, { useEffect, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import { Search, PanelLeft, X, ChevronRight, Boxes } from 'lucide-react';
import { useSearch } from '../../context/SearchContext';
import { NotificationBell } from './NotificationBell';

const ROUTE_BREADCRUMBS = [
  { match: /^\/$/, group: 'Work', label: 'Dashboard' },
  { match: /^\/tickets/, group: 'Work', label: 'Tickets' },
  { match: /^\/workspace/, group: 'Work', label: 'Resolution Workspace' },
  { match: /^\/approvals/, group: 'Work', label: 'Approvals' },
  { match: /^\/notifications/, group: 'Work', label: 'Notifications' },
  { match: /^\/agent-operations/, group: 'Operations', label: 'Agent Operations' },
  { match: /^\/history/, group: 'Operations', label: 'Audit History' },
  { match: /^\/effort-benchmark/, group: 'Operations', label: 'Effort Benchmark' },
  { match: /^\/users/, group: 'Admin', label: 'Accounts' },
  { match: /^\/integrations/, group: 'Admin', label: 'Integrations' },
  { match: /^\/profile/, group: 'Admin', label: 'Settings' },
  { match: /^\/raise-incident/, group: 'Work', label: 'Raise Incident' }
];

export function Header({ isSidebarOpen, toggleSidebar }) {
  const { searchTerm, setSearchTerm } = useSearch();
  const location = useLocation();
  const searchInputRef = useRef(null);

  const ticketDetailMatch = location.pathname.match(/^\/tickets\/([^/]+)$/);
  const crumb = ticketDetailMatch
    ? { group: 'Work', parent: 'Tickets', label: decodeURIComponent(ticketDetailMatch[1]).toUpperCase(), isMono: true }
    : ROUTE_BREADCRUMBS.find((r) => r.match.test(location.pathname)) || {
        group: 'Work',
        label: 'Dashboard'
      };

  useEffect(() => {
    const handleKeyDown = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        searchInputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  return (
    <header
      className={`fixed top-0 right-0 h-16 bg-rn-surface z-40 flex items-center justify-between px-6 gap-4 border-b border-rn-border transition-all duration-300 ease-in-out font-poppins ${
        isSidebarOpen ? 'left-[248px]' : 'left-0'
      }`}
    >
      {/* Left side: Sidebar toggle (when collapsed) & Breadcrumb */}
      <div className="flex items-center gap-3 shrink-0">
        {!isSidebarOpen && (
          <button
            onClick={toggleSidebar}
            className="h-8 w-8 flex items-center justify-center rounded-lg bg-rn-surface border border-rn-border hover:bg-rn-surface-muted text-rn-ink transition-colors shrink-0 cursor-pointer"
            title="Show sidebar"
            aria-label="Show sidebar"
            type="button"
          >
            <PanelLeft className="w-4 h-4" />
          </button>
        )}

        <nav aria-label="Breadcrumb" className="hidden sm:flex items-center gap-2 shrink-0">
          <span className="text-[13px] font-medium text-rn-ink-secondary">{crumb.group}</span>
          <ChevronRight className="w-4 h-4 text-rn-ink" aria-hidden="true" />
          {crumb.parent && (
            <>
              <span className="text-[13px] font-medium text-rn-ink-secondary">{crumb.parent}</span>
              <ChevronRight className="w-4 h-4 text-rn-ink" aria-hidden="true" />
            </>
          )}
          <span className={crumb.isMono ? 'font-sourcecode text-[12px] font-medium text-rn-ink' : 'text-[13px] font-medium text-rn-ink'}>
            {crumb.label}
          </span>
        </nav>
      </div>

      {/* Center: Global Search */}
      <div className="flex-1 max-w-md">
        <div className="relative flex items-center">
          <Search className="w-[18px] h-[18px] absolute left-3 pointer-events-none text-rn-ink" aria-hidden="true" />
          <input
            ref={searchInputRef}
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            aria-label="Global search"
            placeholder="Search tickets, summaries, Salesforce IDs..."
            className="w-full pl-9 pr-16 py-2 rounded-lg bg-rn-surface-muted border border-rn-border text-[13px] text-rn-ink placeholder:text-rn-ink-variant focus:bg-rn-surface focus:border-rn-primary focus:ring-2 focus:ring-rn-primary focus:outline-none transition-colors"
            type="search"
          />
          {searchTerm ? (
            <button
              onClick={() => setSearchTerm('')}
              className="absolute right-2.5 text-rn-ink-variant hover:text-rn-ink cursor-pointer"
              title="Clear search"
              aria-label="Clear search"
              type="button"
            >
              <X className="w-4 h-4" />
            </button>
          ) : (
            <kbd className="absolute right-2.5 px-2 py-0.5 rounded-[6px] bg-rn-surface border border-rn-border font-sourcecode text-[12px] font-medium text-rn-ink-variant pointer-events-none">
              Ctrl+K
            </kbd>
          )}
        </div>
      </div>

      {/* Right side: Environment, Health & Notification Bell */}
      <div className="flex items-center gap-3 shrink-0">
        <span className="hidden md:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-rn-primary-container text-rn-on-primary-container border border-rn-primary-border">
          <Boxes className="w-3.5 h-3.5" aria-hidden="true" />
          <span className="text-[12px] font-medium">Sandbox</span>
        </span>

        <div className="hidden sm:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-rn-success-bg text-rn-success-text border border-rn-success-border">
          <span className="w-2 h-2 rounded-full bg-rn-success shrink-0" aria-hidden="true" />
          <span className="text-[12px] font-medium">Healthy</span>
        </div>

        <NotificationBell />
      </div>
    </header>
  );
}
