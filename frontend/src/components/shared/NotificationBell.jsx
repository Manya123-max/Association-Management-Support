import React, { useState, useEffect, useRef, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiService } from '../../services/apiService';
import { plainNotification } from '../../utils/notificationUtils';

export function NotificationBell() {
  const navigate = useNavigate();
  const [isOpen, setIsOpen] = useState(false);
  const [unreadCount, setUnreadCount] = useState(0);
  const [unreadItems, setUnreadItems] = useState([]);
  const containerRef = useRef(null);

  const fetchUnread = useCallback(async () => {
    try {
      const data = await apiService.getNotifications();
      if (Array.isArray(data)) {
        const unread = data.filter((n) => Boolean(n.unread));
        setUnreadCount(unread.length);
        const latest5 = unread.slice(0, 5).map(plainNotification);
        setUnreadItems(latest5);
      }
    } catch (err) {
      // Ignore polling errors
    }
  }, []);

  useEffect(() => {
    fetchUnread();
    const unsubscribe = apiService.subscribeToEvents((event) => {
      if (['ticket_created', 'ticket_updated', 'ticket_resolved', 'plan_staged', 'run_completed', 'approval_updated'].includes(event?.type)) {
        fetchUnread();
      }
    });
    const interval = setInterval(fetchUnread, 45000);
    return () => {
      unsubscribe();
      clearInterval(interval);
    };
  }, [fetchUnread]);

  // Close on outside click or Escape key
  useEffect(() => {
    const handleClickOutside = (event) => {
      if (containerRef.current && !containerRef.current.contains(event.target)) {
        setIsOpen(false);
      }
    };
    const handleKeyDown = (event) => {
      if (event.key === 'Escape') {
        setIsOpen(false);
      }
    };

    if (isOpen) {
      document.addEventListener('mousedown', handleClickOutside);
      document.addEventListener('keydown', handleKeyDown);
    }
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen]);

  const handleClearItem = async (notifId, e) => {
    e.stopPropagation();
    try {
      await apiService.markNotificationRead(notifId);
      setUnreadItems((prev) => prev.filter((item) => item.id !== notifId));
      setUnreadCount((prev) => Math.max(0, prev - 1));
    } catch (err) {
      console.error('Failed to clear notification:', err);
    }
  };

  const handleClearAll = async (e) => {
    e.stopPropagation();
    try {
      await apiService.markAllNotificationsRead();
      setUnreadItems([]);
      setUnreadCount(0);
    } catch (err) {
      console.error('Failed to clear all notifications:', err);
    }
  };

  const handleItemClick = async (item) => {
    try {
      await apiService.markNotificationRead(item.id);
      setUnreadItems((prev) => prev.filter((i) => i.id !== item.id));
      setUnreadCount((prev) => Math.max(0, prev - 1));
    } catch (_) {}

    setIsOpen(false);
    if (item.ticketId && item.ticketId !== 'This ticket') {
      navigate(`/tickets/${item.ticketId}`);
    } else {
      navigate('/notifications');
    }
  };

  const handleViewAll = () => {
    setIsOpen(false);
    navigate('/notifications');
  };

  const getSeverityBadge = (severity) => {
    switch (severity) {
      case 'Error':
        return <span className="h-2 w-2 rounded-full bg-red-500 shrink-0 mt-1" />;
      case 'Warning':
        return <span className="h-2 w-2 rounded-full bg-amber-500 shrink-0 mt-1" />;
      case 'Success':
        return <span className="h-2 w-2 rounded-full bg-emerald-500 shrink-0 mt-1" />;
      default:
        return <span className="h-2 w-2 rounded-full bg-blue-500 shrink-0 mt-1" />;
    }
  };

  return (
    <div className="relative inline-block text-left" ref={containerRef}>
      {/* Bell Button */}
      <button
        type="button"
        onClick={() => setIsOpen((prev) => !prev)}
        className={`relative h-9 w-9 flex items-center justify-center rounded-lg transition-all cursor-pointer ${
          unreadCount > 0
            ? 'text-gray-900 bg-red-50 hover:bg-red-100 ring-1 ring-red-300 shadow-xs'
            : 'text-gray-600 hover:bg-gray-100 hover:text-gray-900'
        }`}
        title={unreadCount > 0 ? `${unreadCount} unread notification${unreadCount > 1 ? 's' : ''}` : 'Notifications'}
        aria-expanded={isOpen}
      >
        <span className={`material-symbols-outlined text-lg ${unreadCount > 0 ? 'text-red-600 font-bold' : ''}`}>
          notifications
        </span>
        {unreadCount > 0 && (
          <span className="absolute -top-1 -right-1 flex h-4 min-w-4 px-1 items-center justify-center rounded-full bg-red-600 text-white font-mono text-[10px] font-extrabold shadow-xs">
            {unreadCount > 9 ? '9+' : unreadCount}
          </span>
        )}
      </button>

      {/* Dropdown Panel */}
      {isOpen && (
        <div className="absolute right-0 top-full mt-2 w-80 sm:w-96 bg-white rounded-xl shadow-2xl border border-gray-200 z-50 overflow-hidden animate-in fade-in duration-150">
          {/* Header */}
          <div className="px-4 py-3 border-b border-gray-100 flex items-center justify-between bg-gray-50/70">
            <div className="flex items-center gap-2">
              <span className="text-sm font-bold text-gray-900">Notifications</span>
              {unreadCount > 0 && (
                <span className="px-2 py-0.5 rounded-full text-[11px] font-extrabold bg-red-100 text-red-700">
                  {unreadCount}
                </span>
              )}
            </div>
            {unreadCount > 0 && (
              <button
                type="button"
                onClick={handleClearAll}
                className="text-xs font-semibold text-blue-600 hover:underline cursor-pointer"
              >
                Clear all
              </button>
            )}
          </div>

          {/* List of 5 Latest Unread */}
          <div className="divide-y divide-gray-100 max-h-80 overflow-y-auto">
            {unreadItems.length > 0 ? (
              unreadItems.map((item) => (
                <div
                  key={item.id}
                  onClick={() => handleItemClick(item)}
                  className="p-3 hover:bg-gray-50 transition-colors flex items-start justify-between gap-3 cursor-pointer group"
                >
                  <div className="flex items-start gap-2.5 min-w-0">
                    {getSeverityBadge(item.severity)}
                    <div className="min-w-0">
                      <p className="text-xs font-bold text-gray-900 truncate group-hover:text-blue-600">
                        {item.headline}
                      </p>
                      <p className="text-[11px] text-gray-500 line-clamp-1 mt-0.5">
                        {item.detail}
                      </p>
                      <span className="text-[10px] text-gray-400 mt-0.5 block">
                        {item.timeAgo}
                      </span>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={(e) => handleClearItem(item.id, e)}
                    className="text-[11px] font-semibold text-gray-400 hover:text-gray-700 hover:underline shrink-0 px-1 py-0.5 cursor-pointer"
                    title="Mark as read"
                  >
                    Clear
                  </button>
                </div>
              ))
            ) : (
              <div className="py-8 text-center text-xs text-gray-500">
                <span className="material-symbols-outlined text-gray-300 text-3xl block mb-1">
                  mark_email_read
                </span>
                No unread notifications
              </div>
            )}
          </div>

          {/* Footer: View all */}
          <div className="border-t border-gray-100 bg-gray-50/50">
            <button
              type="button"
              onClick={handleViewAll}
              className="w-full py-2.5 text-center text-xs font-bold text-blue-600 hover:bg-gray-100/80 transition-colors cursor-pointer"
            >
              View all
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

