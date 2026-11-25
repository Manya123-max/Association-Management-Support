import React, { useState, useEffect } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import {
  LayoutDashboard,
  Bot,
  Ticket,
  Cpu,
  Activity,
  BarChart3,
  Bell,
  History,
  ShieldCheck,
  Plug,
  ChevronLeft,
  ChevronRight,
  Sparkles
} from 'lucide-react';
import { useTickets } from '../../hooks/useTickets';
import { apiService } from '../../services/apiService';

export function Sidebar({ isOpen = true, onToggle, onClose }) {
  const { tickets } = useTickets();
  const location = useLocation();
  const [unreadNotifs, setUnreadNotifs] = useState(0);

  useEffect(() => {
    let isMounted = true;
    const fetchUnread = async () => {
      try {
        const count = await apiService.getUnreadNotificationCount();
        if (isMounted) setUnreadNotifs(count);
      } catch (err) {}
    };
    fetchUnread();
    const interval = setInterval(fetchUnread, 3000);
    return () => {
      isMounted = false;
      clearInterval(interval);
    };
  }, []);

  const pendingApprovalsCount = tickets ? tickets.filter(t => t.requiresApproval || t.status === 'Awaiting Approval').length : 0;
  const totalAlerts = unreadNotifs > 0 ? unreadNotifs : pendingApprovalsCount;
  const hasAlerts = totalAlerts > 0;

  const navItems = [
    { to: "/", label: "Dashboard", icon: LayoutDashboard },
    { to: "/agent-operations", label: "Agent Operations", icon: Bot },
    { to: "/tickets", label: "Tickets Queue", icon: Ticket, badge: tickets?.length ? String(tickets.length) : null },
    { 
      to: "/notifications", 
      label: "Notifications", 
      icon: Bell, 
      badge: hasAlerts ? String(totalAlerts) : null,
      badgeAlert: hasAlerts
    },
    { to: "/history", label: "Audit History", icon: History },
    { to: "/effort-benchmark", label: "Effort Benchmark", icon: BarChart3 },
    { to: "/governance", label: "Governance", icon: ShieldCheck },
    { to: "/integrations", label: "GitHub Integrations", icon: Plug }
  ];

  return (
    <aside 
      className={`fixed left-0 top-0 h-full w-64 bg-white z-50 flex flex-col justify-between border-r border-slate-200/80 shadow-[1px_0_10px_rgba(0,0,0,0.03)] transition-transform duration-300 ease-in-out font-sans ${
        isOpen ? 'translate-x-0' : '-translate-x-full'
      }`}
    >
      <div className="flex flex-col flex-1 min-h-0">
        {/* Brand Header */}
        <div className="h-16 px-4 flex items-center justify-between border-b border-slate-100 bg-white">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-lg bg-gradient-to-tr from-purple-600 to-indigo-600 flex items-center justify-center text-white shadow-xs shrink-0">
              <Sparkles className="w-4 h-4" />
            </div>
            <div className="flex flex-col min-w-0">
              <span className="text-sm font-bold text-slate-900 tracking-tight leading-tight truncate">
                ResolveNow AI
              </span>
              <span className="text-[10px] font-semibold text-purple-600 tracking-wider uppercase truncate">
                4CECloud Labs
              </span>
            </div>
          </div>

          {onToggle && (
            <button
              onClick={onToggle}
              className="h-7 w-7 hidden lg:flex items-center justify-center rounded-md hover:bg-slate-100 text-slate-400 hover:text-slate-600 transition-colors"
              title="Collapse sidebar"
              type="button"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
          )}

          {onClose && (
            <button
              onClick={onClose}
              className="lg:hidden h-7 w-7 flex items-center justify-center rounded-md hover:bg-slate-100 text-slate-400 hover:text-slate-600 transition-colors"
              title="Close sidebar"
              type="button"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
          )}
        </div>

        {/* Minimal Navigation List with Lucide Icons */}
        <div className="flex-1 overflow-y-auto px-3 py-3 space-y-0.5">
          <nav className="space-y-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.to === "/"}
                  className={({ isActive }) =>
                    `group flex items-center justify-between px-3 py-2 rounded-lg text-xs font-medium transition-all ${
                      isActive
                        ? "bg-purple-50/80 text-purple-700 font-semibold shadow-xs"
                        : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                    }`
                  }
                >
                  {({ isActive }) => (
                    <>
                      <div className="flex items-center gap-2.5 min-w-0">
                        <Icon className={`w-4 h-4 shrink-0 transition-colors ${
                          isActive ? "text-purple-600" : "text-slate-400 group-hover:text-slate-600"
                        }`} />
                        <span className="truncate">{item.label}</span>
                      </div>

                      {item.badge && (
                        <span className={`px-1.5 py-0.5 rounded-full text-[10px] font-bold font-mono ${
                          item.badgeAlert
                            ? "bg-red-100 text-red-700 animate-pulse"
                            : isActive
                            ? "bg-purple-100 text-purple-800"
                            : "bg-slate-100 text-slate-600"
                        }`}>
                          {item.badge}
                        </span>
                      )}
                    </>
                  )}
                </NavLink>
              );
            })}
          </nav>
        </div>
      </div>

      {/* Footer System Status & Profile */}
      <div className="p-3 bg-slate-50/70 border-t border-slate-100 space-y-2.5">
        <div className="flex items-center justify-between px-1">
          <div className="flex items-center gap-1.5">
            <span className="relative flex h-2 w-2">
              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
              <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500"></span>
            </span>
            <span className="text-[11px] font-medium text-slate-500">AI Orchestrator</span>
          </div>
          <span className="text-[10px] font-bold text-emerald-700 bg-emerald-50 px-1.5 py-0.5 rounded">
            Online
          </span>
        </div>

        <div className="flex items-center gap-2.5 pt-1 border-t border-slate-200/50">
          <img
            alt="Alex Chen"
            className="w-7 h-7 rounded-full object-cover ring-1 ring-purple-500/20"
            src="https://images.unsplash.com/photo-1534528741775-53994a69daeb?w=150&auto=format&fit=crop&q=80"
            onError={(e) => {
              e.target.onerror = null;
              e.target.src = "https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?w=150&auto=format&fit=crop&q=80";
            }}
          />
          <div className="flex flex-col min-w-0">
            <span className="text-xs font-semibold text-slate-800 truncate">Alex Chen</span>
            <span className="text-[10px] text-slate-400 truncate">L1 Support Engineer</span>
          </div>
        </div>
      </div>
    </aside>
  );
}
