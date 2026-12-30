import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  User,
  Lock,
  Bell,
  SlidersHorizontal,
  ShieldCheck,
  CheckCircle2,
  XCircle,
  AlertCircle,
  X,
  Check,
  FileEdit,
  RefreshCw,
} from 'lucide-react';
import { apiService } from '../services/apiService';

const TIMEZONE_OPTIONS = [
  'UTC',
  'Asia/Kolkata',
  'America/New_York',
  'America/Chicago',
  'America/Los_Angeles',
  'Europe/London',
  'Europe/Berlin',
  'Asia/Singapore',
  'Australia/Sydney',
];

const TABS = [
  { id: 'profile', label: 'Profile', Icon: User },
  { id: 'security', label: 'Security', Icon: Lock },
  { id: 'notifications', label: 'Notifications', Icon: Bell },
  { id: 'preferences', label: 'Preferences', Icon: SlidersHorizontal },
  { id: 'role', label: 'Role and access', Icon: ShieldCheck },
];

function getInitials(name, email) {
  const src = (name || email || 'U').trim();
  const parts = src.split(/\s+/);
  if (parts.length >= 2) {
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  }
  return src.slice(0, 2).toUpperCase();
}

export function ProfileSettingsPage() {
  const [loading, setLoading] = useState(true);
  const [savingProfile, setSavingProfile] = useState(false);
  const [profile, setProfile] = useState(null);
  const [activeTab, setActiveTab] = useState('profile');
  const [notice, setNotice] = useState(null);

  const [formState, setFormState] = useState({
    full_name: '',
    job_title: '',
    department: '',
    timezone: 'UTC',
    salesforce_profile_name: '',
  });

  const [preferences, setPreferences] = useState({
    email_notifications: true,
    sse_alerts: true,
    default_env: 'sandbox',
  });

  const showNotice = useCallback((type, message) => {
    setNotice({ type, message });
    setTimeout(() => setNotice(null), 5000);
  }, []);

  const syncFromProfile = useCallback((profRes) => {
    setFormState({
      full_name: profRes?.full_name || '',
      job_title: profRes?.job_title || '',
      department: profRes?.department || '',
      timezone: profRes?.timezone || 'UTC',
      salesforce_profile_name: profRes?.salesforce_profile_name || '',
    });
    setPreferences({
      email_notifications: profRes?.preferences?.email_notifications ?? true,
      sse_alerts: profRes?.preferences?.sse_alerts ?? true,
      default_env: profRes?.preferences?.default_env || 'sandbox',
    });
  }, []);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const profRes = await apiService.getMyProfile();
      setProfile(profRes);
      syncFromProfile(profRes);
    } catch (err) {
      showNotice('error', err.message || 'Failed to load settings.');
    } finally {
      setLoading(false);
    }
  }, [showNotice, syncFromProfile]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const hasUnsavedChanges = useMemo(() => {
    if (!profile) return false;
    return (
      formState.full_name !== (profile.full_name || '') ||
      formState.job_title !== (profile.job_title || '') ||
      formState.department !== (profile.department || '') ||
      formState.timezone !== (profile.timezone || 'UTC') ||
      formState.salesforce_profile_name !== (profile.salesforce_profile_name || '') ||
      preferences.email_notifications !== (profile.preferences?.email_notifications ?? true) ||
      preferences.sse_alerts !== (profile.preferences?.sse_alerts ?? true) ||
      preferences.default_env !== (profile.preferences?.default_env || 'sandbox')
    );
  }, [profile, formState, preferences]);

  const handleSaveProfile = async () => {
    setSavingProfile(true);
    try {
      const updated = await apiService.updateMyProfile({
        ...formState,
        preferences,
      });
      setProfile(updated);
      syncFromProfile(updated);
      window.dispatchEvent(new CustomEvent('profileUpdated', { detail: updated }));
      showNotice('success', 'Settings saved.');
    } catch (err) {
      showNotice('error', err.message || 'Failed to save settings.');
    } finally {
      setSavingProfile(false);
    }
  };

  const handleDiscard = () => {
    if (profile) {
      syncFromProfile(profile);
    }
  };

  const initials = getInitials(formState.full_name || profile?.full_name, profile?.email);

  return (
    <div className="w-full max-w-[1440px] mx-auto space-y-6 pb-24 font-poppins">
      {/* Header */}
      <div>
        <h1 className="font-headline text-[24px] leading-[32px] font-semibold tracking-[-0.3px] text-rn-ink">
          Settings
        </h1>
        <p className="text-[13px] leading-[18px] text-rn-ink-secondary mt-0.5">
          Manage your profile, security, notification preferences, and role authority.
        </p>
      </div>

      {/* Notice Banner */}
      {notice && (
        <div
          className={`p-3.5 rounded-[10px] border text-[13px] font-medium flex items-center justify-between gap-3 ${
            notice.type === 'success'
              ? 'bg-rn-success-bg border-rn-success-border text-rn-success-text'
              : 'bg-rn-danger-bg border-rn-danger-border text-rn-danger-text'
          }`}
        >
          <div className="flex items-center gap-2">
            {notice.type === 'success' ? (
              <CheckCircle2 className="w-4 h-4 shrink-0" />
            ) : (
              <AlertCircle className="w-4 h-4 shrink-0" />
            )}
            <span>{notice.message}</span>
          </div>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="p-0.5 rounded hover:bg-white/60 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {loading ? (
        <div className="bg-rn-surface border border-rn-border rounded-[12px] p-12 text-center text-[13px] text-rn-ink-secondary flex items-center justify-center gap-2">
          <RefreshCw className="w-4 h-4 animate-spin text-rn-primary" />
          <span>Loading settings...</span>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* Left Settings Tabs */}
          <nav
            aria-label="Settings sections"
            className="lg:col-span-3 bg-rn-surface border border-rn-border rounded-[12px] p-2 shadow-sm flex flex-col gap-1"
          >
            {TABS.map(({ id, label, Icon }) => {
              const active = activeTab === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => setActiveTab(id)}
                  className={`flex items-center gap-2.5 px-3 py-2 rounded-[8px] text-left text-[13px] transition-colors cursor-pointer ${
                    active
                      ? 'bg-rn-primary-container text-rn-primary border border-rn-primary-border font-medium'
                      : 'text-rn-ink-variant hover:bg-rn-surface-muted border border-transparent font-medium'
                  }`}
                >
                  <Icon className="w-4 h-4 shrink-0" />
                  <span>{label}</span>
                </button>
              );
            })}
          </nav>

          {/* Right Settings Panel */}
          <div className="lg:col-span-9">
            {/* Profile Tab */}
            {activeTab === 'profile' && (
              <section className="bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm space-y-6">
                <div className="flex flex-wrap items-center justify-between gap-4 pb-5 border-b border-rn-border">
                  <div className="flex items-center gap-3.5">
                    <span className="w-12 h-12 rounded-full bg-rn-primary text-white flex items-center justify-center shrink-0 text-[15px] font-semibold">
                      {initials}
                    </span>
                    <div>
                      <h2 className="text-[15px] font-semibold text-rn-ink">
                        {formState.full_name || profile?.full_name || profile?.email || 'Console User'}
                      </h2>
                      <p className="text-[13px] text-rn-ink-secondary">{profile?.email || '—'}</p>
                    </div>
                  </div>
                  {profile?.user_id && (
                    <span className="px-2.5 py-1 rounded-[6px] bg-rn-surface-muted border border-rn-border font-sourcecode text-[12px] text-rn-ink-variant">
                      ID: {profile.user_id}
                    </span>
                  )}
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div>
                    <label
                      htmlFor="prof-name"
                      className="block text-[13px] font-medium text-rn-ink mb-1"
                    >
                      Full name
                    </label>
                    <input
                      id="prof-name"
                      type="text"
                      value={formState.full_name}
                      onChange={(e) => setFormState({ ...formState, full_name: e.target.value })}
                      className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none"
                    />
                  </div>

                  <div>
                    <label
                      htmlFor="prof-title"
                      className="block text-[13px] font-medium text-rn-ink mb-1"
                    >
                      Job title
                    </label>
                    <input
                      id="prof-title"
                      type="text"
                      value={formState.job_title}
                      onChange={(e) => setFormState({ ...formState, job_title: e.target.value })}
                      className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none"
                    />
                  </div>

                  <div>
                    <label
                      htmlFor="prof-dept"
                      className="block text-[13px] font-medium text-rn-ink mb-1"
                    >
                      Department / Team
                    </label>
                    <input
                      id="prof-dept"
                      type="text"
                      value={formState.department}
                      onChange={(e) => setFormState({ ...formState, department: e.target.value })}
                      className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none"
                    />
                  </div>

                  <div>
                    <label
                      htmlFor="prof-tz"
                      className="block text-[13px] font-medium text-rn-ink mb-1"
                    >
                      Time zone
                    </label>
                    <select
                      id="prof-tz"
                      value={formState.timezone}
                      onChange={(e) => setFormState({ ...formState, timezone: e.target.value })}
                      className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer"
                    >
                      {TIMEZONE_OPTIONS.map((tz) => (
                        <option key={tz} value={tz}>
                          {tz}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="md:col-span-2">
                    <label
                      htmlFor="prof-sf"
                      className="block text-[13px] font-medium text-rn-ink mb-1"
                    >
                      Mapped Salesforce Profile Name
                    </label>
                    <input
                      id="prof-sf"
                      type="text"
                      value={formState.salesforce_profile_name}
                      onChange={(e) =>
                        setFormState({ ...formState, salesforce_profile_name: e.target.value })
                      }
                      placeholder="e.g. System Administrator"
                      className="w-full px-3 py-2 rounded-[8px] bg-rn-surface-muted border border-rn-border text-[13px] text-rn-ink-variant focus:bg-rn-surface focus:border-rn-primary focus:outline-none"
                    />
                  </div>
                </div>
              </section>
            )}

            {/* Security Tab */}
            {activeTab === 'security' && (
              <section className="bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm space-y-4">
                <h2 className="text-[15px] font-semibold text-rn-ink">Security</h2>
                <p className="text-[13px] text-rn-ink-secondary">
                  Session identity and authentication enforcement for your ResolveNow AI account.
                </p>

                <div className="p-4 rounded-[10px] bg-rn-surface-muted border border-rn-border space-y-2 text-[13px]">
                  <div className="flex items-center justify-between">
                    <span className="text-rn-ink-secondary">Signed-in email</span>
                    <span className="font-medium text-rn-ink">{profile?.email || '—'}</span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-rn-ink-secondary">Authentication identity</span>
                    <span className="font-sourcecode text-[12px] text-rn-ink">
                      JWT / OAuth Session
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-rn-ink-secondary">Assigned RBAC role</span>
                    <span className="px-2 py-0.5 rounded-[6px] bg-rn-primary-container text-rn-primary border border-rn-primary-border text-[12px] font-medium uppercase">
                      {profile?.role || 'operator'}
                    </span>
                  </div>
                </div>
              </section>
            )}

            {/* Notifications Tab */}
            {activeTab === 'notifications' && (
              <section className="bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm space-y-4">
                <h2 className="text-[15px] font-semibold text-rn-ink">Notification Preferences</h2>
                <label className="flex items-center justify-between p-3.5 rounded-[10px] bg-rn-surface-muted border border-rn-border cursor-pointer">
                  <span className="text-[13px] text-rn-ink">Live SSE alerts in console</span>
                  <input
                    type="checkbox"
                    checked={preferences.sse_alerts}
                    onChange={(e) =>
                      setPreferences((prev) => ({ ...prev, sse_alerts: e.target.checked }))
                    }
                    className="rounded text-rn-primary focus:ring-rn-primary"
                  />
                </label>

                <label className="flex items-center justify-between p-3.5 rounded-[10px] bg-rn-surface-muted border border-rn-border cursor-pointer">
                  <span className="text-[13px] text-rn-ink">Email approval requests</span>
                  <input
                    type="checkbox"
                    checked={preferences.email_notifications}
                    onChange={(e) =>
                      setPreferences((prev) => ({
                        ...prev,
                        email_notifications: e.target.checked,
                      }))
                    }
                    className="rounded text-rn-primary focus:ring-rn-primary"
                  />
                </label>
              </section>
            )}

            {/* Preferences Tab */}
            {activeTab === 'preferences' && (
              <section className="bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm space-y-4">
                <h2 className="text-[15px] font-semibold text-rn-ink">Workspace Preferences</h2>
                <div>
                  <label
                    htmlFor="pref-env"
                    className="block text-[13px] font-medium text-rn-ink mb-1.5"
                  >
                    Default Target Environment
                  </label>
                  <select
                    id="pref-env"
                    value={preferences.default_env}
                    onChange={(e) =>
                      setPreferences((prev) => ({ ...prev, default_env: e.target.value }))
                    }
                    className="w-full max-w-xs px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink cursor-pointer"
                  >
                    <option value="sandbox">Sandbox</option>
                    <option value="production">Production</option>
                  </select>
                </div>
              </section>
            )}

            {/* Role and Access Tab */}
            {activeTab === 'role' && (
              <section className="bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm space-y-5">
                <div className="flex items-center justify-between">
                  <h2 className="text-[15px] font-semibold text-rn-ink">Role &amp; Authority</h2>
                  <span className="px-2.5 py-0.5 rounded-[6px] bg-rn-primary-container text-rn-primary border border-rn-primary-border text-[12px] font-medium uppercase">
                    {profile?.role || 'operator'}
                  </span>
                </div>

                {profile?.role_description && (
                  <p className="text-[13px] text-rn-ink-secondary">{profile.role_description}</p>
                )}

                <div className="space-y-2">
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-rn-ink-variant">
                    Authorized Execution Tiers
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {['L1', 'L2', 'L3'].map((tier) => {
                      const allowed = (profile?.approval_tiers || []).includes(tier);
                      return (
                        <span
                          key={tier}
                          className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-[6px] border text-[12px] font-medium ${
                            allowed
                              ? 'bg-rn-success-bg text-rn-success-text border-rn-success-border'
                              : 'bg-rn-surface-muted text-rn-ink-secondary border-rn-border'
                          }`}
                        >
                          {allowed && <Check className="w-3.5 h-3.5" />}
                          <span>Tier {tier}</span>
                        </span>
                      );
                    })}
                  </div>
                </div>

                <div className="space-y-2 pt-3 border-t border-rn-border">
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-rn-ink-variant">
                    Capability Matrix
                  </p>
                  <div className="space-y-2">
                    {[
                      { key: 'execute_l1_autonomous', label: 'Execute L1 Autonomous Actions' },
                      { key: 'approve_l2_l3', label: 'Approve L2 / L3 Gated Plans' },
                      { key: 'manage_connectors', label: 'Connect & Disconnect Platforms' },
                      { key: 'manage_repositories', label: 'Manage Code Repositories' },
                      { key: 'view_audit_logs', label: 'View Audit & Execution Logs' },
                    ].map((item) => {
                      const granted = Boolean(profile?.permissions?.[item.key]);
                      return (
                        <div
                          key={item.key}
                          className="flex items-center justify-between py-2 px-3 rounded-[8px] bg-rn-surface-muted border border-rn-border text-[13px]"
                        >
                          <span className="text-rn-ink">{item.label}</span>
                          {granted ? (
                            <CheckCircle2 className="w-4 h-4 text-rn-success-text shrink-0" />
                          ) : (
                            <XCircle className="w-4 h-4 text-rn-ink-secondary/40 shrink-0" />
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              </section>
            )}
          </div>
        </div>
      )}

      {/* Sticky Unsaved Changes Bar */}
      {hasUnsavedChanges && (
        <div className="fixed bottom-0 left-0 lg:left-[248px] right-0 z-30 bg-rn-surface border-t border-rn-border px-6 py-3 shadow-lg flex items-center justify-between gap-4">
          <div className="flex items-center gap-2">
            <FileEdit className="w-4 h-4 text-rn-ink" />
            <p className="text-[13px] font-medium text-rn-ink">Unsaved changes in Settings</p>
          </div>
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={handleDiscard}
              className="px-4 py-2 rounded-[8px] border border-rn-border bg-rn-surface text-rn-ink hover:bg-rn-surface-muted text-[13px] font-medium cursor-pointer"
            >
              Discard
            </button>
            <button
              type="button"
              onClick={handleSaveProfile}
              disabled={savingProfile}
              className="px-4 py-2 rounded-[8px] bg-rn-primary hover:bg-rn-primary-hover text-white text-[13px] font-medium cursor-pointer disabled:opacity-50"
            >
              {savingProfile ? 'Saving...' : 'Save'}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
