import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  AlertCircle,
  CheckCircle2,
  Info,
  X,
  Bell,
  ExternalLink,
} from 'lucide-react';
import { useTickets } from '../hooks/useTickets';
import { apiService } from '../services/apiService';
import { plainNotification } from '../utils/notificationUtils';

const PAGE_SIZE = 10;

function getDayGroupLabel(timestamp) {
  if (!timestamp) return 'Earlier';
  const tsMs =
    typeof timestamp === 'number'
      ? timestamp < 10000000000
        ? timestamp * 1000
        : timestamp
      : Date.parse(timestamp);

  if (Number.isNaN(tsMs)) return 'Earlier';

  const date = new Date(tsMs);
  const now = new Date();

  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const startOfDate = new Date(date.getFullYear(), date.getMonth(), date.getDate());
  const diffDays = Math.round((startOfToday - startOfDate) / (1000 * 60 * 60 * 24));

  if (diffDays === 0) return 'Today';
  if (diffDays === 1) return 'Yesterday';

  return date.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });
}

function getTimestampMs(timestamp) {
  if (!timestamp) return 0;
  if (typeof timestamp === 'number') {
    return timestamp < 10000000000 ? timestamp * 1000 : timestamp;
  }
  const parsed = Date.parse(timestamp);
  return Number.isNaN(parsed) ? 0 : parsed;
}

function getSeverityMeta(severity) {
  switch (severity) {
    case 'Warning':
      return {
        label: 'Warning',
        badgeClass: 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border',
        Icon: AlertTriangle,
      };
    case 'Error':
      return {
        label: 'Error',
        badgeClass: 'bg-rn-danger-bg text-rn-danger-text border-rn-danger-border',
        Icon: AlertCircle,
      };
    case 'Success':
      return {
        label: 'Success',
        badgeClass: 'bg-rn-success-bg text-rn-success-text border-rn-success-border',
        Icon: CheckCircle2,
      };
    default:
      return {
        label: 'Info',
        badgeClass: 'bg-rn-info-bg text-rn-info-text border-rn-info-border',
        Icon: Info,
      };
  }
}

export function NotificationCenterPage() {
  const navigate = useNavigate();
  const { approveAction } = useTickets();

  const [notifications, setNotifications] = useState([]);
  const [loading, setLoading] = useState(true);
  const [approvingId, setApprovingId] = useState(null);
  const [approvalError, setApprovalError] = useState(null);

  // Tabs & Filters
  const [activeTab, setActiveTab] = useState('needs_action'); // 'needs_action' | 'all'
  const [selectedSeverity, setSelectedSeverity] = useState('ALL'); // 'ALL' | 'Warning' | 'Error' | 'Success' | 'Information'
  const [selectedSource, setSelectedSource] = useState('ALL'); // 'ALL' | dynamic project key
  const [selectedState, setSelectedState] = useState('ALL'); // 'ALL' | 'UNREAD' | 'READ'
  const [selectedDateRange, setSelectedDateRange] = useState('ALL'); // '7D' | '30D' | 'ALL'
  const [currentPage, setCurrentPage] = useState(1);

  const fetchNotifications = useCallback(async () => {
    try {
      const data = await apiService.getNotifications();
      setNotifications(Array.isArray(data) ? data : []);
    } catch (err) {
      console.error('Failed to fetch notifications:', err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchNotifications();
    const unsubscribe = apiService.subscribeToEvents((event) => {
      if (
        [
          'ticket_created',
          'ticket_updated',
          'ticket_resolved',
          'plan_staged',
          'run_completed',
          'approval_updated',
        ].includes(event?.type)
      ) {
        fetchNotifications();
      }
    });
    const interval = setInterval(fetchNotifications, 45000);
    return () => {
      unsubscribe();
      clearInterval(interval);
    };
  }, [fetchNotifications]);

  const handleMarkAsRead = async (notifId, e) => {
    if (e) e.stopPropagation();
    try {
      await apiService.markNotificationRead(notifId);
      setNotifications((prev) =>
        prev.map((n) => (n.id === notifId ? { ...n, unread: false } : n))
      );
    } catch (err) {
      console.error('Failed to mark notification as read:', err);
    }
  };

  const handleMarkAllRead = async () => {
    try {
      await apiService.markAllNotificationsRead();
      setNotifications((prev) => prev.map((n) => ({ ...n, unread: false })));
    } catch (err) {
      console.error('Failed to mark all as read:', err);
    }
  };

  const handleApprove = async (ticketId, notifId) => {
    if (!ticketId || ticketId === 'This ticket') return;
    setApprovingId(ticketId);
    setApprovalError(null);
    try {
      const res = await approveAction(ticketId);
      if (!res || res.success === false) {
        throw new Error(res?.error || 'Backend approval failed');
      }
      if (notifId) {
        await apiService.markNotificationRead(notifId);
      }
      await fetchNotifications();
      if (res?.sfdcUrl && !res?.escalated && res?.status !== 'needs_human') {
        apiService.openInChrome(res.sfdcUrl);
      }
    } catch (err) {
      console.error('Approval failed:', err);
      setApprovalError(err.message || 'Failed to approve ticket');
    } finally {
      setApprovingId(null);
    }
  };

  const formattedNotifications = useMemo(() => {
    return notifications.map(plainNotification).filter(Boolean);
  }, [notifications]);

  const availableSources = useMemo(() => {
    const keys = new Set();
    formattedNotifications.forEach((n) => {
      if (n.projectKey && n.projectKey !== 'OTHER') {
        keys.add(n.projectKey);
      }
    });
    return Array.from(keys).sort();
  }, [formattedNotifications]);

  const isActionItem = useCallback((n) => {
    return Boolean(n.isApproval || n.severity === 'Warning' || n.severity === 'Error');
  }, []);

  const needsActionCount = useMemo(() => {
    return formattedNotifications.filter((n) => isActionItem(n) && n.unread).length;
  }, [formattedNotifications, isActionItem]);

  const unreadCount = useMemo(() => {
    return formattedNotifications.filter((n) => n.unread).length;
  }, [formattedNotifications]);

  // If there are no unread action items on initial load, default gracefully
  const effectiveNeedsActionItems = useMemo(() => {
    return formattedNotifications.filter((n) => isActionItem(n));
  }, [formattedNotifications, isActionItem]);

  const filteredNotifications = useMemo(() => {
    const nowMs = Date.now();
    let list = [...formattedNotifications];

    if (activeTab === 'needs_action') {
      list = list.filter((n) => isActionItem(n));
    }

    if (selectedSeverity !== 'ALL') {
      list = list.filter((n) => n.severity === selectedSeverity);
    }

    if (selectedSource !== 'ALL') {
      list = list.filter((n) => n.projectKey === selectedSource);
    }

    if (selectedState === 'UNREAD') {
      list = list.filter((n) => n.unread);
    } else if (selectedState === 'READ') {
      list = list.filter((n) => !n.unread);
    }

    if (selectedDateRange === '7D') {
      const cutoff = nowMs - 7 * 24 * 60 * 60 * 1000;
      list = list.filter((n) => getTimestampMs(n.raw?.timestamp) >= cutoff);
    } else if (selectedDateRange === '30D') {
      const cutoff = nowMs - 30 * 24 * 60 * 60 * 1000;
      list = list.filter((n) => getTimestampMs(n.raw?.timestamp) >= cutoff);
    }

    list.sort((a, b) => getTimestampMs(b.raw?.timestamp) - getTimestampMs(a.raw?.timestamp));
    return list;
  }, [
    formattedNotifications,
    activeTab,
    selectedSeverity,
    selectedSource,
    selectedState,
    selectedDateRange,
    isActionItem,
  ]);

  // Reset to page 1 when filters change
  useEffect(() => {
    setCurrentPage(1);
  }, [activeTab, selectedSeverity, selectedSource, selectedState, selectedDateRange]);

  const totalItems = filteredNotifications.length;
  const totalPages = Math.max(1, Math.ceil(totalItems / PAGE_SIZE));
  const safePage = Math.min(currentPage, totalPages);

  const paginatedNotifications = useMemo(() => {
    const startIdx = (safePage - 1) * PAGE_SIZE;
    return filteredNotifications.slice(startIdx, startIdx + PAGE_SIZE);
  }, [filteredNotifications, safePage]);

  // Group paginated notifications by day preserving order
  const groupedByDay = useMemo(() => {
    const groups = [];
    const map = new Map();

    paginatedNotifications.forEach((n) => {
      const dayLabel = getDayGroupLabel(n.raw?.timestamp);
      if (!map.has(dayLabel)) {
        const entry = { dayLabel, items: [] };
        map.set(dayLabel, entry);
        groups.push(entry);
      }
      map.get(dayLabel).items.push(n);
    });

    return groups;
  }, [paginatedNotifications]);

  const startDisplay = totalItems === 0 ? 0 : (safePage - 1) * PAGE_SIZE + 1;
  const endDisplay = Math.min(safePage * PAGE_SIZE, totalItems);

  const handleReview = (n) => {
    if (n.unread) {
      apiService.markNotificationRead(n.id).catch(() => {});
      setNotifications((prev) =>
        prev.map((item) => (item.id === n.id ? { ...item, unread: false } : item))
      );
    }
    if (n.isApproval) {
      navigate('/approvals');
    } else if (n.ticketId && n.ticketId !== 'This ticket') {
      navigate(`/tickets/${n.ticketId}`);
    }
  };

  return (
    <div className="w-full max-w-[1280px] mx-auto space-y-5 pb-12 font-poppins">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="font-headline text-[24px] leading-[32px] font-semibold tracking-[-0.3px] text-rn-ink">
            Notifications
          </h1>
          <p className="text-[13px] leading-[18px] text-rn-ink-secondary mt-0.5">
            What the AI has resolved, and what needs a human decision.
          </p>
        </div>

        <button
          type="button"
          onClick={handleMarkAllRead}
          disabled={unreadCount === 0}
          className="inline-flex items-center justify-center px-4 py-2 rounded-[8px] bg-rn-primary hover:bg-rn-primary-hover text-white text-[13px] font-medium transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed self-start sm:self-auto"
        >
          Mark all read
        </button>
      </div>

      {/* Approval Error Banner */}
      {approvalError && (
        <div className="p-3.5 rounded-[10px] bg-rn-danger-bg border border-rn-danger-border text-rn-danger-text text-[13px] font-medium flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{approvalError}</span>
          </div>
          <button
            type="button"
            onClick={() => setApprovalError(null)}
            className="p-1 rounded-[6px] hover:bg-white/60 transition-colors cursor-pointer"
            aria-label="Dismiss error"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Tabs & Filters Card */}
      <div className="bg-rn-surface border border-rn-border rounded-[12px] p-3.5 shadow-sm flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        {/* Tabs */}
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setActiveTab('needs_action')}
            className={`px-3.5 py-1.5 rounded-[8px] text-[13px] font-medium transition-colors cursor-pointer ${
              activeTab === 'needs_action'
                ? 'bg-rn-primary-container text-rn-primary font-semibold'
                : 'text-rn-ink-secondary hover:text-rn-ink hover:bg-rn-surface-muted'
            }`}
          >
            Needs action ({needsActionCount > 0 ? needsActionCount : effectiveNeedsActionItems.length})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('all')}
            className={`px-3.5 py-1.5 rounded-[8px] text-[13px] font-medium transition-colors cursor-pointer ${
              activeTab === 'all'
                ? 'bg-rn-primary-container text-rn-primary font-semibold'
                : 'text-rn-ink-secondary hover:text-rn-ink hover:bg-rn-surface-muted'
            }`}
          >
            All ({formattedNotifications.length})
          </button>
        </div>

        {/* Filter Dropdowns */}
        <div className="flex items-center gap-2 flex-wrap">
          <select
            aria-label="Filter by severity"
            value={selectedSeverity}
            onChange={(e) => setSelectedSeverity(e.target.value)}
            className="bg-rn-surface border border-rn-border rounded-[8px] px-3 py-1.5 text-[12px] font-medium text-rn-ink focus:outline-none focus:border-rn-primary cursor-pointer"
          >
            <option value="ALL">Severity: All</option>
            <option value="Warning">Severity: Warning</option>
            <option value="Error">Severity: Error</option>
            <option value="Success">Severity: Success</option>
            <option value="Information">Severity: Info</option>
          </select>

          <select
            aria-label="Filter by source"
            value={selectedSource}
            onChange={(e) => setSelectedSource(e.target.value)}
            className="bg-rn-surface border border-rn-border rounded-[8px] px-3 py-1.5 text-[12px] font-medium text-rn-ink focus:outline-none focus:border-rn-primary cursor-pointer"
          >
            <option value="ALL">Source: All</option>
            {availableSources.map((src) => (
              <option key={src} value={src}>
                Source: {src}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by state"
            value={selectedState}
            onChange={(e) => setSelectedState(e.target.value)}
            className="bg-rn-surface border border-rn-border rounded-[8px] px-3 py-1.5 text-[12px] font-medium text-rn-ink focus:outline-none focus:border-rn-primary cursor-pointer"
          >
            <option value="ALL">State: All</option>
            <option value="UNREAD">State: Unread</option>
            <option value="READ">State: Read</option>
          </select>

          <select
            aria-label="Filter by date range"
            value={selectedDateRange}
            onChange={(e) => setSelectedDateRange(e.target.value)}
            className="bg-rn-surface border border-rn-border rounded-[8px] px-3 py-1.5 text-[12px] font-medium text-rn-ink focus:outline-none focus:border-rn-primary cursor-pointer"
          >
            <option value="ALL">All time</option>
            <option value="7D">Last 7 days</option>
            <option value="30D">Last 30 days</option>
          </select>
        </div>
      </div>

      {/* Grouped Notifications Feed */}
      {groupedByDay.length > 0 ? (
        <div className="bg-rn-surface border border-rn-border rounded-[12px] shadow-sm overflow-hidden">
          {groupedByDay.map((group) => (
            <div key={group.dayLabel}>
              {/* Day Header */}
              <div className="bg-rn-surface-muted px-5 py-2 border-b border-rn-border">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-rn-ink-secondary">
                  {group.dayLabel}
                </span>
              </div>

              {/* Rows */}
              <div className="divide-y divide-rn-border">
                {group.items.map((n) => {
                  const meta = getSeverityMeta(n.severity);
                  const SeverityIcon = meta.Icon;
                  const isApproving = approvingId === n.ticketId;

                  return (
                    <div
                      key={n.id}
                      className="px-5 py-4 flex flex-col md:flex-row md:items-center justify-between gap-4 hover:bg-rn-surface-muted/40 transition-colors"
                    >
                      {/* Left: Unread dot + Headline + Ticket ID + Detail */}
                      <div className="flex items-start gap-3 min-w-0">
                        <div className="pt-1.5 shrink-0 w-2">
                          {n.unread && (
                            <span
                              className="block w-2 h-2 rounded-full bg-rn-primary"
                              title="Unread"
                            />
                          )}
                        </div>

                        <div className="min-w-0">
                          <div className="flex items-center gap-2 flex-wrap">
                            <h3 className="text-[14px] font-semibold text-rn-ink leading-snug">
                              {n.headline}
                            </h3>
                            {n.ticketId && n.ticketId !== 'This ticket' && (
                              <span className="font-sourcecode text-[12px] font-medium text-rn-primary">
                                {n.ticketId}
                              </span>
                            )}
                          </div>

                          <p className="text-[13px] text-rn-ink-secondary mt-0.5 leading-relaxed">
                            {n.detail}
                          </p>

                          {n.sfdcUrl && (
                            <a
                              href={n.sfdcUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 text-[12px] font-medium text-rn-primary hover:underline mt-1"
                            >
                              <span>Open in Salesforce</span>
                              <ExternalLink className="w-3 h-3" />
                            </a>
                          )}
                        </div>
                      </div>

                      {/* Right: Time ago + Severity badge + Review/Approve + Dismiss */}
                      <div className="flex items-center gap-2.5 shrink-0 self-end md:self-center">
                        <span className="text-[12px] text-rn-ink-secondary whitespace-nowrap mr-1">
                          {n.timeAgo}
                        </span>

                        <span
                          className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] text-[12px] font-medium border whitespace-nowrap ${meta.badgeClass}`}
                        >
                          <SeverityIcon className="w-3.5 h-3.5" />
                          <span>{meta.label}</span>
                        </span>

                        {n.isApproval && n.ticketId && n.ticketId !== 'This ticket' && (
                          <button
                            type="button"
                            onClick={() => handleApprove(n.ticketId, n.id)}
                            disabled={isApproving}
                            className="px-3 py-1.5 rounded-[8px] bg-rn-primary hover:bg-rn-primary-hover text-white text-[12px] font-medium transition-colors cursor-pointer disabled:opacity-50 whitespace-nowrap"
                          >
                            {isApproving ? 'Approving...' : 'Approve'}
                          </button>
                        )}

                        {(n.isApproval || (n.ticketId && n.ticketId !== 'This ticket')) && (
                          <button
                            type="button"
                            onClick={() => handleReview(n)}
                            className="px-3 py-1.5 rounded-[8px] border border-rn-border bg-rn-surface hover:bg-rn-surface-muted text-rn-ink text-[12px] font-medium transition-colors cursor-pointer whitespace-nowrap"
                          >
                            Review
                          </button>
                        )}

                        <button
                          type="button"
                          onClick={(e) => handleMarkAsRead(n.id, e)}
                          disabled={!n.unread}
                          title={n.unread ? 'Mark as read' : 'Already read'}
                          aria-label="Mark notification as read"
                          className="p-1.5 rounded-[6px] text-rn-ink-secondary hover:text-rn-ink hover:bg-rn-surface-muted transition-colors cursor-pointer disabled:opacity-30 disabled:cursor-default"
                        >
                          <X className="w-4 h-4" />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="bg-rn-surface border border-rn-border rounded-[12px] p-12 text-center shadow-sm">
          <Bell className="w-8 h-8 text-rn-ink-secondary/40 mx-auto mb-2.5" />
          <p className="text-[14px] font-semibold text-rn-ink">
            {loading ? 'Loading notifications...' : 'No notifications found'}
          </p>
          <p className="text-[13px] text-rn-ink-secondary mt-1">
            {loading
              ? 'Fetching the latest updates from your workspace.'
              : 'Everything is calm and up to date.'}
          </p>
        </div>
      )}

      {/* Pagination Footer */}
      {totalItems > 0 && (
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-1">
          <p className="text-[12px] text-rn-ink-secondary">
            Showing {startDisplay}–{endDisplay} of {totalItems}{' '}
            {activeTab === 'needs_action' ? 'action items' : 'notifications'}
          </p>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
              disabled={safePage <= 1}
              className="px-3 py-1.5 rounded-[8px] border border-rn-border bg-rn-surface text-[12px] font-medium text-rn-ink hover:bg-rn-surface-muted disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer transition-colors"
            >
              Previous
            </button>

            {Array.from({ length: totalPages }, (_, idx) => idx + 1).map((page) => (
              <button
                key={page}
                type="button"
                onClick={() => setCurrentPage(page)}
                className={`w-8 h-8 rounded-[8px] text-[12px] font-medium transition-colors cursor-pointer ${
                  page === safePage
                    ? 'bg-rn-primary-container text-rn-primary border border-rn-primary-border font-semibold'
                    : 'border border-rn-border bg-rn-surface text-rn-ink hover:bg-rn-surface-muted'
                }`}
              >
                {page}
              </button>
            ))}

            <button
              type="button"
              onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
              disabled={safePage >= totalPages}
              className="px-3 py-1.5 rounded-[8px] border border-rn-border bg-rn-surface text-[12px] font-medium text-rn-ink hover:bg-rn-surface-muted disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer transition-colors"
            >
              Next
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
