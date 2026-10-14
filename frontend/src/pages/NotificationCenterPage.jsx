import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { useTickets } from '../hooks/useTickets';
import { apiService } from '../services/apiService';

export function NotificationCenterPage() {
  const navigate = useNavigate();
  const { approveAction, refreshTickets } = useTickets();
  const [notifications, setNotifications] = useState([]);
  const [loading, setLoading] = useState(true);
  const [activeTab, setActiveTab] = useState('ALL');
  const [approvingId, setApprovingId] = useState(null);
  const [approvalError, setApprovalError] = useState(null);

  const fetchNotifications = useCallback(async () => {
    try {
      const data = await apiService.getNotifications();
      const sorted = (data || []).sort((a, b) => {
        if (Boolean(a.unread) !== Boolean(b.unread)) return a.unread ? -1 : 1;
        return (b.timestamp || 0) - (a.timestamp || 0);
      });
      setNotifications(sorted);
    } catch (err) {
      console.error("Failed to fetch notifications:", err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchNotifications();
    const interval = setInterval(fetchNotifications, 3000);
    return () => clearInterval(interval);
  }, [fetchNotifications]);

  const handleMarkAsRead = async (notifId, e) => {
    if (e) e.stopPropagation();
    await apiService.markNotificationRead(notifId);
    setNotifications(prev => prev.map(n => n.id === notifId ? { ...n, unread: false } : n));
  };

  const handleMarkAllRead = async () => {
    await apiService.markAllNotificationsRead();
    setNotifications(prev => prev.map(n => ({ ...n, unread: false })));
  };

  const handleClearStale = async () => {
    await apiService.clearStaleNotifications();
    setNotifications([]);
  };

  const handleApprove = async (ticketId, notifId) => {
    setApprovingId(ticketId);
    setApprovalError(null);
    try {
      const res = await approveAction(ticketId);
      if (!res || res.success === false) {
        throw new Error(res?.error || "Backend approval failed");
      }
      if (notifId) {
        await apiService.markNotificationRead(notifId);
      }
      await fetchNotifications();
      if (res?.escalated || res?.status === 'needs_human') {
        setApprovalError(null);
      } else if (res?.sfdcUrl) {
        apiService.openInChrome(res.sfdcUrl);
      }
    } catch (err) {
      console.error("Approval failed:", err);
      setApprovalError(err.message || "Failed to approve ticket");
    } finally {
      setApprovingId(null);
    }
  };

  const isApprovalNotification = (n) => {
    const t1 = n.type || '';
    const t2 = n.notif_type || '';
    return t1 === 'approval-required' || t1 === 'approval_required' || t2 === 'approval-required' || t2 === 'approval_required';
  };

  const pendingApprovals = notifications.filter(isApprovalNotification);
  const autoResolved = notifications.filter(n => n.type === 'auto-resolved' || n.notif_type === 'auto-resolved' || n.type === 'approved' || n.notif_type === 'approved');
  const unreadCount = notifications.filter(n => n.unread).length;

  let filtered = notifications;
  if (activeTab === 'APPROVAL_REQUIRED') {
    filtered = pendingApprovals;
  } else if (activeTab === 'AUTO_RESOLVED') {
    filtered = autoResolved;
  }

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200 pb-12">
      {/* Top Header */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs">
        <div className="flex flex-col space-y-1 min-w-0">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl lg:text-3xl font-bold text-on-surface tracking-tight">
              Real-Time Notification Center &amp; Live Alerts
            </h1>
            {unreadCount > 0 && (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-extrabold bg-error/10 text-error border border-error/30 animate-pulse">
                <span className="w-2 h-2 rounded-full bg-error"></span>
                {unreadCount} Unread
              </span>
            )}
          </div>
          <p className="text-sm font-normal text-on-surface-variant">
            Live operational notification feed for automated AI resolutions and high-effort human approval requests.
          </p>
        </div>

        <div className="flex items-center gap-2 self-start lg:self-auto shrink-0 flex-wrap">
          <button
            onClick={handleClearStale}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-bold text-error bg-error/10 hover:bg-error/20 border border-error/20 transition-colors cursor-pointer"
            type="button"
            title="Purge old historical notifications"
          >
            <span className="material-symbols-outlined text-sm">delete_sweep</span>
            Clear Stale Alerts
          </button>

          {unreadCount > 0 && (
            <button
              onClick={handleMarkAllRead}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-bold text-secondary bg-surface-container hover:bg-surface-container-high transition-colors cursor-pointer"
              type="button"
            >
              <span className="material-symbols-outlined text-sm">done_all</span>
              Mark All as Read
            </button>
          )}
        </div>
      </div>

      {/* Filter Tabs */}
      <div className="flex items-center gap-2 border-b border-outline-variant/20 pb-3 flex-wrap">
        <button
          onClick={() => setActiveTab('ALL')}
          className={`px-4 py-2 rounded-lg text-xs font-bold transition-all cursor-pointer ${
            activeTab === 'ALL'
              ? 'bg-primary text-on-primary shadow-xs'
              : 'bg-surface-container-low text-on-surface-variant hover:bg-surface-container hover:text-on-surface'
          }`}
        >
          All Notifications ({notifications.length})
        </button>
        <button
          onClick={() => setActiveTab('APPROVAL_REQUIRED')}
          className={`px-4 py-2 rounded-lg text-xs font-bold transition-all flex items-center gap-1.5 cursor-pointer ${
            activeTab === 'APPROVAL_REQUIRED'
              ? 'bg-error-container text-on-error-container border border-error/30 shadow-xs'
              : 'bg-surface-container-low text-on-surface-variant hover:bg-surface-container hover:text-on-surface'
          }`}
        >
          {pendingApprovals.length > 0 && <span className="h-2 w-2 rounded-full bg-error animate-pulse"></span>}
          Action Required ({pendingApprovals.length})
        </button>
        <button
          onClick={() => setActiveTab('AUTO_RESOLVED')}
          className={`px-4 py-2 rounded-lg text-xs font-bold transition-all cursor-pointer ${
            activeTab === 'AUTO_RESOLVED'
              ? 'bg-secondary-fixed text-on-secondary-fixed shadow-xs'
              : 'bg-surface-container-low text-on-surface-variant hover:bg-surface-container hover:text-on-surface'
          }`}
        >
          Resolved &amp; Executed ({autoResolved.length})
        </button>
      </div>

      {/* Live Alerts Stream */}
      <div className="flex flex-col gap-4">
        {filtered && filtered.length > 0 ? (
          filtered.map((n) => {
            const ticketId = n.ticketId || n.ticket_id || '';
            const isApprovalNeeded = isApprovalNotification(n);

            const isP1 = n.operationalPriority === 'P1' || n.severity === 'warning';
            const isUnread = Boolean(n.unread);
            const timeStr = n.time || (n.timestamp ? new Date(n.timestamp * 1000).toLocaleTimeString() : 'Just now');

            return (
              <div 
                key={n.id} 
                className={`p-5 rounded-xl bg-surface-container-lowest shadow-xs flex flex-col gap-3 transition-all relative ${
                  isUnread
                    ? (isApprovalNeeded 
                        ? 'border-2 border-error border-l-8 border-l-error bg-error/5 ring-1 ring-error/20' 
                        : 'border-2 border-secondary border-l-8 border-l-secondary bg-secondary-fixed/5 ring-1 ring-secondary/20')
                    : 'border border-outline-variant/20 opacity-90'
                }`}
              >
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0 flex-wrap">
                    {/* Unread indicator dot */}
                    {isUnread && (
                      <span className="relative flex h-2.5 w-2.5 mr-1" title="Unread notification">
                        <span className={`animate-ping absolute inline-flex h-full w-full rounded-full opacity-75 ${isApprovalNeeded ? 'bg-error' : 'bg-secondary'}`}></span>
                        <span className={`relative inline-flex rounded-full h-2.5 w-2.5 ${isApprovalNeeded ? 'bg-error' : 'bg-secondary'}`}></span>
                      </span>
                    )}

                    {ticketId && (
                      <span className="px-2.5 py-0.5 rounded text-xs font-mono font-extrabold bg-primary-container text-on-primary-container">
                        {ticketId}
                      </span>
                    )}
                    <span className="text-base font-bold text-on-surface truncate">
                      {n.title}
                    </span>
                    
                    {/* Status & Risk Badges */}
                    {isApprovalNeeded ? (
                      <span className="px-2.5 py-0.5 rounded text-xs font-bold bg-error-container text-on-error-container flex items-center gap-1 border border-error/30">
                        <span className="material-symbols-outlined text-xs">warning</span>
                        Effort: {n.effortLevel || 'High'} | Security: {n.securityRisk || 'Sensitive'}
                      </span>
                    ) : (
                      <span className="px-2.5 py-0.5 rounded text-xs font-semibold bg-emerald-100 text-emerald-800 flex items-center gap-1">
                        <span className="material-symbols-outlined text-xs">verified</span>
                        {n.type === 'approved' ? 'Approved & Executed' : 'Auto-Resolved'}
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-3 shrink-0">
                    <span className="text-xs text-on-surface-variant font-medium">{timeStr}</span>
                    {isUnread && (
                      <button
                        onClick={(e) => handleMarkAsRead(n.id, e)}
                        className="text-[11px] font-bold text-secondary hover:underline cursor-pointer"
                        type="button"
                        title="Mark this alert as read"
                      >
                        Mark read
                      </button>
                    )}
                  </div>
                </div>

                <p className="text-xs text-on-surface-variant leading-relaxed font-normal">
                  {n.message || n.summary}
                </p>

                {/* Salesforce Link */}
                {n.sfdcUrl && (
                  <div className="p-3 rounded-lg bg-secondary-fixed/20 font-mono text-xs text-on-surface flex flex-wrap items-center justify-between gap-2 border border-secondary/30">
                    <span className="flex items-center gap-1.5 font-bold text-secondary">
                      <span className="material-symbols-outlined text-sm">cloud_done</span>
                      Salesforce Record: <strong className="text-secondary font-extrabold">{n.sfdcCaseId || 'Active'}</strong>
                    </span>
                    <a 
                      href={n.sfdcUrl} 
                      target="_blank" 
                      rel="noopener noreferrer" 
                      className="text-secondary font-extrabold hover:underline flex items-center gap-1 cursor-pointer"
                    >
                      <span>View in Salesforce</span>
                      <span className="material-symbols-outlined text-xs">open_in_new</span>
                    </a>
                  </div>
                )}

                {/* Action Buttons Footer */}
                <div className="flex items-center justify-between pt-2 border-t border-outline-variant/15">
                  <div className="flex items-center gap-2 text-xs text-on-surface-variant font-semibold">
                    <span className="material-symbols-outlined text-sm text-secondary">smart_toy</span>
                    <span>System: <strong className="text-on-surface font-bold">Two-Tier Autonomous Engine</strong></span>
                  </div>

                  <div className="flex items-center gap-2">
                    {isApprovalNeeded ? (
                      <button
                        onClick={() => handleApprove(ticketId, n.id)}
                        disabled={approvingId === ticketId}
                        className="px-4 py-2 rounded-lg bg-emerald-600 text-white text-xs font-extrabold shadow-xs hover:bg-emerald-700 transition-all active:scale-95 flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                      >
                        {approvingId === ticketId ? (
                          <>
                            <span className="material-symbols-outlined text-base animate-spin">autorenew</span>
                            <span>Executing Salesforce Action...</span>
                          </>
                        ) : (
                          <>
                            <span className="material-symbols-outlined text-base">check_circle</span>
                            <span>Approve &amp; Execute</span>
                          </>
                        )}
                      </button>
                    ) : null}

                    {ticketId && (
                      <button 
                        onClick={() => {
                          if (isUnread) apiService.markNotificationRead(n.id);
                          navigate(`/tickets/${ticketId}`);
                        }} 
                        className="px-3.5 py-1.5 rounded-lg bg-primary text-on-primary text-xs font-bold shadow-xs hover:bg-primary/90 transition-all active:scale-95 cursor-pointer"
                      >
                        Open Workspace
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })
        ) : (
          <div className="p-8 text-center text-on-surface-variant bg-surface-container-lowest rounded-xl border border-outline-variant/20 shadow-xs text-sm font-medium">
            {loading ? "Loading notifications..." : "No alerts found for selected filter."}
          </div>
        )}
      </div>
    </div>
  );
}


