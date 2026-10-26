import React, { useState, useEffect } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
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
  
  const activeTicketIdFromUrl = location.pathname.startsWith('/tickets/') && location.pathname.split('/')[2] 
    ? location.pathname.split('/')[2].toUpperCase() 
    : null;
  const activeTicketId = activeTicketIdFromUrl || (tickets && tickets.length > 0 ? tickets[0].id : null);

  const hasPendingApprovals = tickets && tickets.some(t => t.requiresApproval || t.status === 'Awaiting Approval');
  const pendingCount = tickets ? tickets.filter(t => t.requiresApproval || t.status === 'Awaiting Approval').length : 0;
  const totalAlerts = unreadNotifs > 0 ? unreadNotifs : pendingCount;
  const hasAlerts = totalAlerts > 0;

  const navItems = [
    { to: "/", label: "Dashboard", icon: "dashboard" },
    { to: "/tickets", label: "Tickets Queue", icon: "confirmation_number" },
    { to: "/agent-operations", label: "Agent Operations", icon: "smart_toy" },
    { 
      to: "/notifications", 
      label: "Notifications", 
      icon: "notifications",
      badge: hasAlerts ? String(totalAlerts) : null,
      badgeType: "alert",
      showRedDot: hasAlerts
    },
    { to: "/history", label: "Audit History", icon: "history" },
    { to: "/profile", label: "Governance & Role", icon: "admin_panel_settings" },
    { to: "/raise-incident", label: "Raise Incident", icon: "add_alert" },
  ];

  return (
    <aside className={`fixed left-0 top-0 h-full w-64 bg-surface-container-lowest z-50 flex flex-col justify-between shadow-[0_1px_12px_rgba(0,0,0,0.08)] border-r border-outline-variant/30 transition-transform duration-300 ease-in-out ${
      isOpen ? 'translate-x-0' : '-translate-x-full'
    }`}>
      <div className="flex flex-col flex-1 min-h-0">
        {/* Logo Header matching Claude UI style with sidebar toggle */}
        <div className="h-16 px-4 flex items-center justify-between bg-surface-container-lowest border-b border-outline-variant/20">
          <div className="flex items-center gap-2.5 min-w-0">
            {onToggle && (
              <button
                onClick={onToggle}
                className="h-8 w-8 flex items-center justify-center rounded-lg hover:bg-surface-container text-on-surface-variant hover:text-on-surface transition-all shrink-0 cursor-pointer"
                title="Hide sidebar"
                type="button"
              >
                <span className="material-symbols-outlined text-xl">side_navigation</span>
              </button>
            )}
            <div className="flex flex-col min-w-0">
              <span className="font-title-md text-title-md text-on-surface truncate leading-tight font-bold">Customer Support Management</span>
              <span className="font-label-xs text-label-xs text-secondary truncate uppercase tracking-wider font-semibold">Powered by 4CE Cloud Lab</span>
            </div>
          </div>
          {onClose && (
            <button
              onClick={onClose}
              className="lg:hidden h-8 w-8 flex items-center justify-center rounded-md hover:bg-surface-container text-on-surface-variant hover:text-on-surface transition-colors cursor-pointer"
              title="Close Sidebar"
              type="button"
            >
              <span className="material-symbols-outlined text-lg">close</span>
            </button>
          )}
        </div>

        {/* Navigation Items */}
        <div className="flex-1 overflow-y-auto px-3 py-4 space-y-1">
          <nav className="space-y-1">
            {navItems.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                className={({ isActive }) =>
                  `flex items-center justify-between px-3 py-2.5 rounded transition-colors ${
                    isActive
                      ? "bg-surface-container-high text-on-surface font-semibold"
                      : "text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
                  }`
                }
              >
                <div className="flex items-center gap-space-sm min-w-0">
                  <div className="relative flex items-center">
                    <span className="material-symbols-outlined text-lg">{item.icon}</span>
                    {item.showRedDot && (
                      <span className="absolute -top-1 -right-1 flex h-2.5 w-2.5">
                        <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-error opacity-75"></span>
                        <span className="relative inline-flex rounded-full h-2.5 w-2.5 bg-error"></span>
                      </span>
                    )}
                  </div>
                  <span className="font-body-md text-body-md truncate">{item.label}</span>
                </div>
                {item.badge && (
                  <span
                    className={`px-2 py-0.5 rounded-full font-label-xs text-label-xs font-bold ${
                      item.badgeType === "live"
                        ? "bg-secondary-fixed text-on-secondary-fixed font-semibold"
                        : item.badgeType === "alert"
                        ? "bg-error-container text-on-error-container font-extrabold"
                        : item.badgeType === "secondary"
                        ? "bg-secondary-fixed-dim text-on-secondary-fixed font-semibold"
                        : "bg-surface-container-high text-on-surface font-medium"
                    }`}
                  >
                    {item.badge}
                  </span>
                )}
              </NavLink>
            ))}
          </nav>
        </div>
      </div>

      {/* Footer Profile & Live Status */}
      <div className="p-space-md bg-surface-container-low/50 space-y-space-md border-t border-outline-variant/20">
        <div className="flex items-center justify-between px-space-xs py-space-2xs">
          <div className="flex items-center gap-space-xs">
            <span className="relative flex h-2 w-2">
              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-secondary opacity-75"></span>
              <span className="relative inline-flex rounded-full h-2 w-2 bg-secondary"></span>
            </span>
            <span className="font-label-xs text-label-xs text-on-surface-variant">AI Orchestrator Engine</span>
          </div>
          <span className="font-label-xs text-label-xs font-semibold text-on-surface">Online</span>
        </div>

        <div className="flex items-center gap-space-sm pt-space-xs">
          <img
            alt="Alex Chen Headshot"
            className="w-8 h-8 rounded-full object-cover ring-1 ring-primary/30"
            src="https://images.unsplash.com/photo-1534528741775-53994a69daeb?w=150&auto=format&fit=crop&q=80"
            onError={(e) => {
              e.target.onerror = null;
              e.target.src = "https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?w=150&auto=format&fit=crop&q=80";
            }}
          />
          <div className="flex flex-col min-w-0">
            <span className="font-title-md text-title-md text-on-surface truncate font-semibold">Alex Chen</span>
            <span className="font-label-xs text-label-xs text-on-surface-variant truncate">L1 Support Engineer</span>
          </div>
        </div>
      </div>
    </aside>
  );
}
