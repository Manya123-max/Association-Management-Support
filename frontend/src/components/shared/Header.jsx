import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { Search, Bell, PanelLeft, X } from 'lucide-react';
import { useSearch } from '../../context/SearchContext';
import { apiService } from '../../services/apiService';

export function Header({ onSimulateInflux, isSidebarOpen, toggleSidebar }) {
  const navigate = useNavigate();
  const { searchTerm, setSearchTerm } = useSearch();
  const [unreadCount, setUnreadCount] = useState(0);

  useEffect(() => {
    let isMounted = true;
    const updateCount = async () => {
      try {
        const count = await apiService.getUnreadNotificationCount();
        if (isMounted) setUnreadCount(count);
      } catch (err) {}
    };

    updateCount();
    const interval = setInterval(updateCount, 3000);
    return () => {
      isMounted = false;
      clearInterval(interval);
    };
  }, []);

  return (
    <header className={`fixed top-0 right-0 h-16 bg-white/95 backdrop-blur-md z-40 border-b border-slate-200/80 shadow-[0_1px_3px_rgba(0,0,0,0.02)] flex items-center justify-between px-6 gap-4 transition-all duration-300 ease-in-out font-sans ${
      isSidebarOpen ? 'left-64' : 'left-0'
    }`}>
      {/* Search Input & Sidebar Toggle */}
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
              className="absolute right-2.5 text-xs text-slate-400 hover:text-slate-600 p-0.5"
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

        {/* Notifications Icon Button */}
        <button
          onClick={() => navigate('/notifications')}
          className={`relative h-9 w-9 flex items-center justify-center rounded-xl border transition-all cursor-pointer ${
            unreadCount > 0 
              ? 'text-rose-600 bg-rose-50 border-rose-200 hover:bg-rose-100' 
              : 'text-slate-500 bg-white border-slate-200 hover:bg-slate-50 hover:text-slate-800'
          }`}
          title={unreadCount > 0 ? `${unreadCount} unread notifications` : "Notification Center"}
          type="button"
        >
          <Bell className="w-4 h-4" />
          {unreadCount > 0 && (
            <span className="absolute -top-1 -right-1 flex h-4 min-w-4 px-1 items-center justify-center rounded-full bg-rose-600 text-white font-mono text-[9px] font-extrabold shadow-sm animate-pulse">
              {unreadCount > 9 ? '9+' : unreadCount}
            </span>
          )}
        </button>
      </div>
    </header>
  );
}
