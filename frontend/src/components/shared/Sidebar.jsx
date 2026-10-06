import React, { useState, useEffect } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import { useTickets } from '../../hooks/useTickets';
import { apiService } from '../../services/apiService';

export function Sidebar() {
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
    { to: "/", label: "Dashboard", icon: "dashboard", badge: "Live", badgeType: "live" },
    { to: "/tickets", label: "Tickets Queue", icon: "confirmation_number", badge: "Live", badgeType: "live" },
    { to: "/agent-operations", label: "Agent Operations", icon: "smart_toy", badge: "4 Active", badgeType: "secondary" },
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
    <aside className="fixed left-0 top-0 h-full w-nav-sidebar-w bg-surface-container-lowest z-50 flex flex-col justify-between shadow-[0_1px_8px_rgba(0,0,0,0.04)] border-r border-outline-variant/30">
      <div className="flex flex-col flex-1 min-h-0">
        {/* Logo Header */}
        <div className="h-16 px-5 flex items-center gap-space-sm bg-surface-container-lowest border-b border-outline-variant/20">
          <div className="w-8 h-8 rounded-lg bg-primary text-on-primary flex items-center justify-center shadow-xs shrink-0">
            <span className="material-symbols-outlined text-xl">smart_toy</span>
          </div>
          <div className="flex flex-col min-w-0">
            <span className="font-title-md text-title-md text-on-surface truncate leading-tight font-bold">AI Managed Services</span>
            <span className="font-label-xs text-label-xs text-secondary truncate uppercase tracking-wider font-semibold">NexusOps Console</span>
          </div>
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
