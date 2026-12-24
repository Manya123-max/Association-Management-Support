import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { useTickets } from '../hooks/useTickets';
import { apiService } from '../services/apiService';
import { plainNotification } from '../utils/notificationUtils';

export function NotificationCenterPage() {
  const navigate = useNavigate();
  const { approveAction } = useTickets();

  const [notifications, setNotifications] = useState([]);
  const [loading, setLoading] = useState(true);
  const [approvingId, setApprovingId] = useState(null);
  const [approvalError, setApprovalError] = useState(null);

  // Filters & Sorting state
  const [selectedChip, setSelectedChip] = useState('All'); // 'All' | 'Error' | 'Warning' | 'Information' | 'Success'
  const [sortOrder, setSortOrder] = useState('recent'); // 'recent' | 'oldest'
  const [selectedSource, setSelectedSource] = useState('ALL'); // 'ALL' | dynamic project key
  const [selectedStatus, setSelectedStatus] = useState('ALL'); // 'ALL' | 'UNREAD' | 'READ'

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
      if (['ticket_created', 'ticket_updated', 'ticket_resolved', 'plan_staged', 'run_completed', 'approval_updated'].includes(event?.type)) {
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

  const handleClearOld = async () => {
    try {
      await apiService.clearStaleNotifications();
      setNotifications([]);
    } catch (err) {
      console.error('Failed to clear old alerts:', err);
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
      if (res?.escalated || res?.status === 'needs_human') {
        setApprovalError(null);
      } else if (res?.sfdcUrl) {
        apiService.openInChrome(res.sfdcUrl);
      }
    } catch (err) {
      console.error('Approval failed:', err);
      setApprovalError(err.message || 'Failed to approve ticket');
    } finally {
      setApprovingId(null);
    }
  };

  // Format all notifications through the plain language utility
  const formattedNotifications = useMemo(() => {
    return notifications.map(plainNotification).filter(Boolean);
  }, [notifications]);

  // Dynamic project sources extracted from ticket keys (KAN-512 -> KAN). Never hardcode!
  const availableSources = useMemo(() => {
    const keys = new Set();
    formattedNotifications.forEach((n) => {
      if (n.projectKey && n.projectKey !== 'OTHER') {
        keys.add(n.projectKey);
      }
    });
    return Array.from(keys).sort();
  }, [formattedNotifications]);

  // Overall severity counts for filter chips
  const counts = useMemo(() => {
    const map = {
      All: formattedNotifications.length,
      Error: 0,
      Warning: 0,
      Information: 0,
      Success: 0
    };
    formattedNotifications.forEach((n) => {
      if (map[n.severity] !== undefined) {
        map[n.severity]++;
      }
    });
    return map;
  }, [formattedNotifications]);

  // Filter and Sort logic
  const filteredNotifications = useMemo(() => {
    let list = [...formattedNotifications];

    // 1. Chip Filter
    if (selectedChip !== 'All') {
      list = list.filter((n) => n.severity === selectedChip);
    }

    // 2. Source Filter
    if (selectedSource !== 'ALL') {
      list = list.filter((n) => n.projectKey === selectedSource);
    }

    // 3. Status Filter
    if (selectedStatus === 'UNREAD') {
      list = list.filter((n) => n.unread);
    } else if (selectedStatus === 'READ') {
      list = list.filter((n) => !n.unread);
    }

    // 4. Sort Order
    list.sort((a, b) => {
      const tsA = a.raw?.timestamp || 0;
      const tsB = b.raw?.timestamp || 0;
      return sortOrder === 'oldest' ? tsA - tsB : tsB - tsA;
    });

    return list;
  }, [formattedNotifications, selectedChip, selectedSource, selectedStatus, sortOrder]);

  // Group notifications by severity: Error, Warning, Information, Success
  const groups = useMemo(() => {
    const errorItems = filteredNotifications.filter((n) => n.severity === 'Error');
    const warningItems = filteredNotifications.filter((n) => n.severity === 'Warning');
    const infoItems = filteredNotifications.filter((n) => n.severity === 'Information');
    const successItems = filteredNotifications.filter((n) => n.severity === 'Success');

    return [
      { name: 'Error Notifications', severity: 'Error', items: errorItems },
      { name: 'Warning Notifications', severity: 'Warning', items: warningItems },
      { name: 'Information Notifications', severity: 'Information', items: infoItems },
      { name: 'Success Notifications', severity: 'Success', items: successItems }
    ];
  }, [filteredNotifications]);

  // Chip toggle handler: clicking active chip goes back to 'All'
  const handleChipClick = (chipName) => {
    setSelectedChip((prev) => (prev === chipName ? 'All' : chipName));
  };

  // Visual assets & colors per severity
  const getSeverityStyles = (severity) => {
    switch (severity) {
      case 'Error':
        return {
          rowBg: 'bg-red-50/70 border-red-200/90',
          iconBg: 'bg-red-100 text-red-600',
          iconSymbol: '✕',
          timeColor: 'text-red-600'
        };
      case 'Warning':
        return {
          rowBg: 'bg-amber-50/70 border-amber-200/90',
          iconBg: 'bg-amber-100 text-amber-700',
          iconSymbol: '▲',
          timeColor: 'text-amber-700'
        };
      case 'Information':
        return {
          rowBg: 'bg-blue-50/70 border-blue-200/90',
          iconBg: 'bg-blue-100 text-blue-600',
          iconSymbol: 'ℹ',
          timeColor: 'text-blue-600'
        };
      case 'Success':
        return {
          rowBg: 'bg-emerald-50/70 border-emerald-200/90',
          iconBg: 'bg-emerald-100 text-emerald-600',
          iconSymbol: '✔',
          timeColor: 'text-emerald-600'
        };
      default:
        return {
          rowBg: 'bg-gray-50 border-gray-200',
          iconBg: 'bg-gray-100 text-gray-600',
          iconSymbol: '•',
          timeColor: 'text-gray-600'
        };
    }
  };

  return (
    <div className="w-full max-w-6xl mx-auto space-y-6 pb-16 animate-in fade-in duration-150">
      {/* Top Header */}
      <div className="flex items-center justify-between pt-2">
        <h1 className="text-3xl font-extrabold text-gray-900 tracking-tight">
          Inbox
        </h1>

        <div className="flex items-center gap-6">
          <button
            type="button"
            onClick={handleMarkAllRead}
            className="text-sm font-semibold text-blue-600 hover:text-blue-800 hover:underline cursor-pointer"
          >
            Mark all as read
          </button>
          <button
            type="button"
            onClick={handleClearOld}
            className="text-sm font-semibold text-red-500 hover:text-red-700 hover:underline cursor-pointer"
          >
            Clear old alerts
          </button>
        </div>
      </div>

      {/* Approval Error Banner */}
      {approvalError && (
        <div className="p-4 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs font-semibold flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span className="material-symbols-outlined text-base">error</span>
            <span>{approvalError}</span>
          </div>
          <button
            type="button"
            onClick={() => setApprovalError(null)}
            className="text-red-700 hover:text-red-900 font-bold ml-4 cursor-pointer"
          >
            ✕
          </button>
        </div>
      )}

      {/* Manage Notifications Card */}
      <div className="bg-white rounded-xl border border-gray-200/90 shadow-xs p-5 md:p-6 space-y-4">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          {/* Card Title & Subtitle */}
          <div>
            <h2 className="text-base md:text-lg font-bold text-gray-900">
              Manage Notifications
            </h2>
            <p className="text-xs text-gray-500 font-normal mt-0.5">
              What the AI has fixed, and what needs a person.
            </p>
          </div>

          {/* Filter Chips */}
          <div className="flex items-center gap-2.5 flex-wrap">
            {/* All Chip */}
            <button
              type="button"
              onClick={() => handleChipClick('All')}
              className={`px-3.5 py-1.5 rounded-md text-xs font-semibold relative transition-all cursor-pointer select-none ${
                selectedChip === 'All'
                  ? 'bg-gray-900 text-white shadow-xs'
                  : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
              }`}
            >
              All
            </button>

            {/* Error Chip */}
            <button
              type="button"
              onClick={() => handleChipClick('Error')}
              className={`px-3.5 py-1.5 rounded-md text-xs font-semibold relative transition-all cursor-pointer select-none ${
                selectedChip === 'Error'
                  ? 'bg-red-600 text-white shadow-xs'
                  : 'bg-red-50 text-red-700 border border-red-200/70 hover:bg-red-100'
              }`}
            >
              Error
              {counts.Error > 0 && (
                <span className="absolute -top-1.5 -right-1.5 min-w-4 h-4 px-1 rounded-full bg-red-500 text-white text-[10px] font-bold flex items-center justify-center leading-none shadow-xs">
                  {counts.Error}
                </span>
              )}
            </button>

            {/* Warning Chip */}
            <button
              type="button"
              onClick={() => handleChipClick('Warning')}
              className={`px-3.5 py-1.5 rounded-md text-xs font-semibold relative transition-all cursor-pointer select-none ${
                selectedChip === 'Warning'
                  ? 'bg-amber-600 text-white shadow-xs'
                  : 'bg-amber-50 text-amber-800 border border-amber-200/70 hover:bg-amber-100'
              }`}
            >
              Warning
              {counts.Warning > 0 && (
                <span className="absolute -top-1.5 -right-1.5 min-w-4 h-4 px-1 rounded-full bg-red-500 text-white text-[10px] font-bold flex items-center justify-center leading-none shadow-xs">
                  {counts.Warning}
                </span>
              )}
            </button>

            {/* Information Chip */}
            <button
              type="button"
              onClick={() => handleChipClick('Information')}
              className={`px-3.5 py-1.5 rounded-md text-xs font-semibold relative transition-all cursor-pointer select-none ${
                selectedChip === 'Information'
                  ? 'bg-blue-600 text-white shadow-xs'
                  : 'bg-blue-50 text-blue-800 border border-blue-200/70 hover:bg-blue-100'
              }`}
            >
              Information
              {counts.Information > 0 && (
                <span className="absolute -top-1.5 -right-1.5 min-w-4 h-4 px-1 rounded-full bg-red-500 text-white text-[10px] font-bold flex items-center justify-center leading-none shadow-xs">
                  {counts.Information}
                </span>
              )}
            </button>

            {/* Success Chip */}
            <button
              type="button"
              onClick={() => handleChipClick('Success')}
              className={`px-3.5 py-1.5 rounded-md text-xs font-semibold relative transition-all cursor-pointer select-none ${
                selectedChip === 'Success'
                  ? 'bg-emerald-600 text-white shadow-xs'
                  : 'bg-emerald-50 text-emerald-800 border border-emerald-200/70 hover:bg-emerald-100'
              }`}
            >
              Success
              {counts.Success > 0 && (
                <span className="absolute -top-1.5 -right-1.5 min-w-4 h-4 px-1 rounded-full bg-red-500 text-white text-[10px] font-bold flex items-center justify-center leading-none shadow-xs">
                  {counts.Success}
                </span>
              )}
            </button>
          </div>
        </div>

        {/* Right-Aligned Dropdowns Row */}
        <div className="flex items-center justify-end gap-5 pt-2 border-t border-gray-100 flex-wrap">
          {/* Sort Dropdown */}
          <div className="flex items-center gap-1.5 text-xs text-gray-600 font-medium">
            <select
              value={sortOrder}
              onChange={(e) => setSortOrder(e.target.value)}
              className="bg-transparent text-xs font-semibold text-gray-700 border-0 cursor-pointer focus:outline-none focus:ring-0 py-0.5"
            >
              <option value="recent">Recent</option>
              <option value="oldest">Oldest</option>
            </select>
          </div>

          {/* Source Dropdown (Dynamic from ticket keys) */}
          <div className="flex items-center gap-1.5 text-xs text-gray-600 font-medium">
            <select
              value={selectedSource}
              onChange={(e) => setSelectedSource(e.target.value)}
              className="bg-transparent text-xs font-semibold text-gray-700 border-0 cursor-pointer focus:outline-none focus:ring-0 py-0.5"
            >
              <option value="ALL">Source: all</option>
              {availableSources.map((source) => (
                <option key={source} value={source}>
                  Source: {source}
                </option>
              ))}
            </select>
          </div>

          {/* Status Dropdown */}
          <div className="flex items-center gap-1.5 text-xs text-gray-600 font-medium">
            <select
              value={selectedStatus}
              onChange={(e) => setSelectedStatus(e.target.value)}
              className="bg-transparent text-xs font-semibold text-gray-700 border-0 cursor-pointer focus:outline-none focus:ring-0 py-0.5"
            >
              <option value="ALL">Status: all</option>
              <option value="UNREAD">Status: unread</option>
              <option value="READ">Status: read</option>
            </select>
          </div>
        </div>
      </div>

      {/* Grouped Notifications List */}
      <div className="space-y-8">
        {filteredNotifications.length > 0 ? (
          groups.map((group) => {
            // Hide any group that has no items
            if (group.items.length === 0) return null;

            return (
              <div key={group.name} className="space-y-3">
                <h3 className="text-sm md:text-base font-bold text-gray-900 tracking-tight">
                  {group.name}
                </h3>

                <div className="space-y-3">
                  {group.items.map((n) => {
                    const styles = getSeverityStyles(n.severity);
                    const isApproving = approvingId === n.ticketId;

                    return (
                      <div
                        key={n.id}
                        className={`rounded-xl border p-4 md:p-5 relative flex flex-col md:flex-row md:items-center justify-between gap-4 transition-all duration-150 ${styles.rowBg}`}
                      >
                        {/* Top-Right Corner Close Button (Marks row as read) */}
                        <button
                          type="button"
                          onClick={(e) => handleMarkAsRead(n.id, e)}
                          className="absolute top-3 right-3 text-gray-400 hover:text-gray-700 text-xs p-1 rounded-sm transition-colors cursor-pointer"
                          title="Mark as read"
                        >
                          ✕
                        </button>

                        {/* Left Side: Round Icon & Text Block */}
                        <div className="flex items-start gap-4 min-w-0 pr-6 md:pr-0">
                          {/* Round Icon */}
                          <div
                            className={`h-10 w-10 md:h-11 md:w-11 rounded-full flex items-center justify-center font-bold text-base shrink-0 mt-0.5 ${styles.iconBg}`}
                          >
                            <span>{styles.iconSymbol}</span>
                          </div>

                          {/* Headline + Detail Text */}
                          <div className="min-w-0">
                            <div className="flex items-center gap-2 flex-wrap">
                              {/* Blue dot for unread */}
                              {n.unread && (
                                <span
                                  className="h-2 w-2 rounded-full bg-blue-600 inline-block shrink-0"
                                  title="Unread notification"
                                />
                              )}
                              <h4 className="text-sm font-bold text-gray-900 leading-snug">
                                {n.headline}
                              </h4>
                            </div>

                            {/* One Short Paragraph of Plain Detail */}
                            <p className="text-xs text-gray-600 mt-1 leading-relaxed">
                              {n.detail}
                            </p>

                            {/* Optional Salesforce Link */}
                            {n.sfdcUrl && (
                              <div className="mt-1.5">
                                <a
                                  href={n.sfdcUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex items-center gap-1 text-xs text-blue-600 hover:underline font-semibold cursor-pointer"
                                >
                                  <span>Open in Salesforce</span>
                                  <span className="material-symbols-outlined text-[13px]">
                                    open_in_new
                                  </span>
                                </a>
                              </div>
                            )}
                          </div>
                        </div>

                        {/* Right Side: Timestamp Icon & Action Buttons */}
                        <div className="flex items-center gap-3 self-end md:self-center shrink-0">
                          {/* Time Ago Indicator */}
                          <span
                            className={`text-xs font-semibold flex items-center gap-1 mr-1 whitespace-nowrap ${styles.timeColor}`}
                          >
                            <span className="text-[11px]">{styles.iconSymbol}</span>
                            <span>{n.timeAgo}</span>
                          </span>

                          {/* Approve and Run Button (ONLY on approval rows) */}
                          {n.isApproval && (
                            <button
                              type="button"
                              onClick={() => handleApprove(n.ticketId, n.id)}
                              disabled={isApproving}
                              className="bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs uppercase px-4 py-2 rounded-lg transition-colors cursor-pointer disabled:opacity-50 shadow-xs whitespace-nowrap"
                            >
                              {isApproving ? 'Approving...' : 'Approve and run'}
                            </button>
                          )}

                          {/* Open Ticket Button */}
                          {n.ticketId && n.ticketId !== 'This ticket' && (
                            <button
                              type="button"
                              onClick={() => {
                                if (n.unread) apiService.markNotificationRead(n.id);
                                navigate(`/tickets/${n.ticketId}`);
                              }}
                              className="bg-blue-600 hover:bg-blue-700 text-white font-bold text-xs uppercase px-4 py-2 rounded-lg transition-colors cursor-pointer shadow-xs whitespace-nowrap"
                            >
                              Open ticket
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })
        ) : (
          <div className="bg-white rounded-xl border border-gray-200/90 p-12 text-center shadow-xs">
            <span className="material-symbols-outlined text-gray-300 text-4xl block mb-2">
              inbox
            </span>
            <p className="text-sm font-semibold text-gray-700">
              {loading ? 'Loading notifications...' : 'No notifications found.'}
            </p>
            <p className="text-xs text-gray-400 mt-1">
              {loading ? 'Please wait a moment.' : 'Everything is calm and up to date.'}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
