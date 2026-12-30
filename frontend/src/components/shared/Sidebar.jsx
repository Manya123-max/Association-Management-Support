import React, { useState, useEffect } from 'react';
import { NavLink } from 'react-router-dom';
import {
  LayoutDashboard,
  Bot,
  Ticket,
  BarChart3,
  Bell,
  History,
  ClipboardCheck,
  LogOut,
  UserCog,
  Plug,
  Settings,
  Menu,
  CheckCircle2,
  Building2,
  X
} from 'lucide-react';
import { useTickets } from '../../hooks/useTickets';
import { apiService } from '../../services/apiService';
import { useAuth } from '../../context/AuthContext';

function getInitials(nameOrEmail) {
  const raw = (nameOrEmail || '?').trim();
  const parts = raw.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return raw.slice(0, 2).toUpperCase();
}

export function Sidebar({ isOpen = true, onToggle, onClose }) {
  const { tickets } = useTickets();
  const { user, logout } = useAuth();
  const [unreadNotifs, setUnreadNotifs] = useState(0);
  // Approval requests addressed to the signed-in user, so the badge is personal rather than global.
  const [approvalCount, setApprovalCount] = useState(0);
  const [userProfile, setUserProfile] = useState(null);

  useEffect(() => {
    let isMounted = true;
    const fetchProfile = async () => {
      try {
        const data = await apiService.getMyProfile();
        if (isMounted && data) setUserProfile(data);
      } catch (err) { }
    };
    fetchProfile();

    const handleProfileUpdated = (e) => {
      if (e?.detail) setUserProfile(e.detail);
      else fetchProfile();
    };
    window.addEventListener('profileUpdated', handleProfileUpdated);
    return () => {
      isMounted = false;
      window.removeEventListener('profileUpdated', handleProfileUpdated);
    };
  }, []);

  useEffect(() => {
    let isMounted = true;
    const fetchUnread = async () => {
      try {
        const count = await apiService.getUnreadNotificationCount();
        if (isMounted) setUnreadNotifs(count);
      } catch (err) { }
    };
    const fetchApprovals = async () => {
      try {
        const mine = await apiService.getMyApprovals();
        if (isMounted) setApprovalCount(Array.isArray(mine) ? mine.length : 0);
      } catch (err) { }
    };
    fetchUnread();
    fetchApprovals();
    const unsubscribe = apiService.subscribeToEvents((event) => {
      if (['ticket_created', 'ticket_updated', 'ticket_resolved', 'plan_staged', 'run_completed', 'approval_updated'].includes(event?.type)) {
        fetchUnread();
        fetchApprovals();
      }
    });
    const interval = setInterval(fetchUnread, 45000);
    const approvalsInterval = setInterval(fetchApprovals, 60000);
    return () => {
      isMounted = false;
      unsubscribe();
      clearInterval(interval);
      clearInterval(approvalsInterval);
    };
  }, []);

  const pendingApprovalsCount = tickets ? tickets.filter(t => t.requiresApproval || t.status === 'Awaiting Approval').length : 0;
  const totalAlerts = unreadNotifs > 0 ? unreadNotifs : pendingApprovalsCount;
  const hasAlerts = totalAlerts > 0;

  const navSections = [
    {
      title: 'WORK',
      items: [
        { to: '/', label: 'Dashboard', icon: LayoutDashboard, end: true },
        {
          to: '/tickets',
          label: 'Tickets',
          icon: Ticket,
          badge: tickets?.length ? String(tickets.length) : null,
          badgeTone: 'neutral'
        },
        {
          to: '/approvals',
          label: 'Approvals',
          icon: ClipboardCheck,
          badge: approvalCount ? String(approvalCount) : null,
          badgeTone: 'warning'
        },
        {
          to: '/notifications',
          label: 'Notifications',
          icon: Bell,
          badge: hasAlerts ? String(totalAlerts) : null,
          badgeTone: hasAlerts ? 'danger' : 'neutral'
        }
      ]
    },
    {
      title: 'OPERATIONS',
      items: [
        { to: '/agent-operations', label: 'Agent Operations', icon: Bot },
        { to: '/history', label: 'Audit History', icon: History },
        { to: '/effort-benchmark', label: 'Effort Benchmark', icon: BarChart3 }
      ]
    },
    {
      title: 'ADMIN',
      items: [
        { to: '/users', label: 'Accounts', icon: UserCog, adminOnly: true },
        { to: '/companies', label: 'Companies', icon: Building2, platformOnly: true },
        { to: '/integrations', label: 'Integrations', icon: Plug },
        { to: '/profile', label: 'Settings', icon: Settings }
      ]
    }
  ];

  const badgeClasses = (tone) => {
    if (tone === 'warning') {
      return 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border';
    }
    if (tone === 'danger') {
      return 'bg-rn-danger-bg text-rn-danger-text border-rn-danger-border';
    }
    return 'bg-rn-surface-muted text-rn-ink-variant border-rn-border';
  };

  const displayName = userProfile?.full_name || user?.username || user?.email || 'Not signed in';
  const displayRole = userProfile?.job_title || (user?.role ? user.role.replace('_', ' ') : 'No role');

  return (
    <aside
      className={`fixed left-0 top-0 h-full w-[248px] bg-rn-surface z-50 flex flex-col justify-between border-r border-rn-border transition-transform duration-300 ease-in-out font-poppins ${
        isOpen ? 'translate-x-0' : '-translate-x-full'
      }`}
    >
      <div className="flex flex-col flex-1 min-h-0">
        {/* Brand Header */}
        <div className="h-16 px-4 border-b border-rn-border flex items-center justify-between gap-2 bg-rn-surface shrink-0">
          <NavLink to="/" className="flex items-center gap-2 min-w-0">
            <svg className="w-9 h-7 shrink-0" viewBox="0 0 40 32" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
              <path d="M25 6H3V13A4 4 0 0 1 3 21V28H20" stroke="#171123" strokeWidth="2.6" strokeLinecap="square" strokeLinejoin="miter" />
              <path d="M23.5 28H31V21A4 4 0 0 1 31 13V12" stroke="#6F2DBD" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
              <path d="M12.5 17.5L16.5 21.5L34 4" stroke="#6F2DBD" strokeWidth="2.8" strokeLinecap="round" strokeLinejoin="round" />
              <circle cx="11" cy="16" r="2.2" fill="#FFFFFF" stroke="#6F2DBD" strokeWidth="2.2" />
              <circle cx="35.5" cy="3.5" r="2.2" fill="#FFFFFF" stroke="#6F2DBD" strokeWidth="2.2" />
            </svg>
            <div className="min-w-0">
              <p className="text-[15px] font-semibold text-rn-ink leading-tight tracking-[-0.1px] truncate">
                ResolveNow AI
              </p>
              <p className="text-[11px] font-medium text-rn-primary uppercase tracking-wider truncate">
                4CECloud Labs
              </p>
            </div>
          </NavLink>

          {onToggle && (
            <button
              onClick={onToggle}
              className="w-8 h-8 hidden lg:flex items-center justify-center rounded-lg bg-rn-surface text-rn-ink-variant border border-rn-border hover:bg-rn-surface-muted transition-colors shrink-0 cursor-pointer"
              title="Collapse sidebar"
              aria-label="Collapse sidebar"
              type="button"
            >
              <Menu className="w-4 h-4 text-rn-ink" />
            </button>
          )}

          {onClose && (
            <button
              onClick={onClose}
              className="lg:hidden w-8 h-8 flex items-center justify-center rounded-lg bg-rn-surface text-rn-ink-variant border border-rn-border hover:bg-rn-surface-muted transition-colors shrink-0 cursor-pointer"
              title="Close sidebar"
              aria-label="Close sidebar"
              type="button"
            >
              <X className="w-4 h-4 text-rn-ink" />
            </button>
          )}
        </div>

        {/* Grouped Navigation */}
        <nav aria-label="Primary navigation" className="flex-1 overflow-y-auto p-2 flex flex-col gap-4">
          {navSections.map((section) => {
            const visibleItems = section.items.filter(
              (item) =>
                (!item.adminOnly || user?.role === 'admin') &&
                (!item.platformOnly || user?.is_platform_admin)
            );
            if (!visibleItems.length) return null;

            return (
              <div key={section.title}>
                <p className="px-2 mb-1 text-[11px] font-medium text-rn-ink-secondary uppercase tracking-wider">
                  {section.title}
                </p>
                <ul className="flex flex-col gap-1">
                  {visibleItems.map((item) => {
                    const Icon = item.icon;
                    return (
                      <li key={item.to}>
                        <NavLink
                          to={item.to}
                          end={item.end}
                          className={({ isActive }) =>
                            `flex items-center justify-between gap-2 px-2.5 py-2 rounded-lg text-[13px] font-medium transition-colors ${
                              isActive
                                ? 'bg-rn-primary-container text-rn-on-primary-container border border-rn-primary-border'
                                : 'text-rn-ink-variant hover:bg-rn-surface-muted border border-transparent'
                            }`
                          }
                        >
                          {({ isActive }) => (
                            <>
                              <span className="flex items-center gap-2.5 min-w-0">
                                <Icon
                                  className={`w-[18px] h-[18px] shrink-0 ${
                                    isActive ? 'text-rn-on-primary-container' : 'text-rn-ink'
                                  }`}
                                />
                                <span className="truncate">{item.label}</span>
                              </span>

                              {item.badge && (
                                <span
                                  className={`inline-flex items-center justify-center min-w-6 h-6 px-1.5 rounded-full border text-[12px] font-medium tabular-nums ${badgeClasses(
                                    item.badgeTone
                                  )}`}
                                >
                                  {item.badge}
                                </span>
                              )}
                            </>
                          )}
                        </NavLink>
                      </li>
                    );
                  })}
                </ul>
              </div>
            );
          })}
        </nav>
      </div>

      {/* Footer System Status & Profile */}
      <div className="p-2 border-t border-rn-border flex flex-col gap-2 bg-rn-surface">
        <div className="flex items-center justify-between gap-2 px-2.5 py-2 rounded-lg bg-rn-success-bg border border-rn-success-border">
          <span className="flex items-center gap-2">
            <CheckCircle2 className="w-[18px] h-[18px] text-rn-success-text shrink-0" />
            <span className="text-[12px] font-medium text-rn-success-text">Agents online</span>
          </span>
        </div>

        <div className="flex items-center gap-2 p-1.5">
          <NavLink
            to="/profile"
            className={({ isActive }) =>
              `flex items-center gap-2.5 p-1 -m-1 rounded-lg flex-1 min-w-0 transition-colors ${
                isActive ? 'bg-rn-primary-container/60' : 'hover:bg-rn-surface-muted'
              }`
            }
            title="Open Profile Settings & Platform Connectors"
          >
            <span className="w-8 h-8 rounded-full bg-rn-primary-container text-rn-on-primary-container border border-rn-primary-border flex items-center justify-center shrink-0 text-[12px] font-medium">
              {getInitials(displayName)}
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-[13px] font-medium text-rn-ink truncate">{displayName}</p>
              <p className="text-[12px] text-rn-ink-secondary truncate capitalize">{displayRole}</p>
              {user?.company_name && !user.is_platform_admin && (
                <p className="text-[11px] font-medium text-rn-primary truncate">{user.company_name}</p>
              )}
            </div>
          </NavLink>

          {user && (
            <button
              type="button"
              onClick={logout}
              title="Sign out"
              aria-label="Sign out"
              className="p-1.5 rounded-lg text-rn-ink-secondary hover:text-rn-ink hover:bg-rn-surface-muted transition-colors cursor-pointer shrink-0"
            >
              <LogOut className="w-4 h-4" />
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}
