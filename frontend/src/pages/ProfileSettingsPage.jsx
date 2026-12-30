import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  User,
  Shield,
  CheckCircle2,
  XCircle,
  ExternalLink,
  RefreshCw,
  Plug,
  Cloud,
  GitBranch,
  KeyRound,
  Save,
  Sliders,
  AlertCircle,
  Sparkles,
  Globe,
  Clock,
  Building2,
  Mail,
  Lock
} from 'lucide-react';
import { apiService } from '../services/apiService';
import { SavedConnections } from '../components/profile/SavedConnections';
import { ConfirmDialog, JiraSitePicker, SalesforceOrgDialog } from '../components/profile/ConnectionDialogs';

const TIMEZONE_OPTIONS = [
  'UTC',
  'Asia/Kolkata',
  'America/New_York',
  'America/Chicago',
  'America/Los_Angeles',
  'Europe/London',
  'Europe/Berlin',
  'Asia/Singapore',
  'Australia/Sydney'
];

export function ProfileSettingsPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();

  const [loading, setLoading] = useState(true);
  const [savingProfile, setSavingProfile] = useState(false);
  const [profile, setProfile] = useState(null);
  const [connectors, setConnectors] = useState([]);

  // Editable General Information Form State
  const [formState, setFormState] = useState({
    full_name: '',
    job_title: '',
    department: '',
    timezone: 'UTC',
    salesforce_profile_name: ''
  });

  // General Preferences State
  const [preferences, setPreferences] = useState({
    email_notifications: true,
    sse_alerts: true,
    default_env: 'sandbox'
  });

  // Connector interaction states
  // Sandbox logins only work on test.salesforce.com; every other org, Developer Edition included, uses login.
  const [sfEnvChoice, setSfEnvChoice] = useState('production');
  const [sfAddress, setSfAddress] = useState('');
  const [testingProvider, setTestingProvider] = useState(null);
  const [redirectingProvider, setRedirectingProvider] = useState(null);
  const [busyConnectionId, setBusyConnectionId] = useState(null);
  const [confirmation, setConfirmation] = useState(null);
  const [sfOrgDialogOpen, setSfOrgDialogOpen] = useState(false);
  const [jiraSelection, setJiraSelection] = useState(null);

  // Jira API Token fallback modal
  const [jiraModalOpen, setJiraModalOpen] = useState(false);
  const [jiraTokenForm, setJiraTokenForm] = useState({
    site_url: '',
    email: '',
    api_token: ''
  });
  const [savingJiraToken, setSavingJiraToken] = useState(false);

  // Toast Notification Banner
  const [notice, setNotice] = useState(null);

  const showNotice = useCallback((type, message) => {
    setNotice({ type, message });
    setTimeout(() => setNotice(null), 6000);
  }, []);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [profRes, connRes] = await Promise.all([
        apiService.getMyProfile(),
        apiService.getPlatformConnectors()
      ]);

      setProfile(profRes);
      setFormState({
        full_name: profRes.full_name || '',
        job_title: profRes.job_title || '',
        department: profRes.department || '',
        timezone: profRes.timezone || 'UTC',
        salesforce_profile_name: profRes.salesforce_profile_name || ''
      });
      setPreferences({
        email_notifications: profRes.preferences?.email_notifications ?? true,
        sse_alerts: profRes.preferences?.sse_alerts ?? true,
        default_env: profRes.preferences?.default_env || 'sandbox'
      });
      setConnectors(connRes?.connectors || []);
    } catch (err) {
      showNotice('error', err.message || 'Failed to load profile settings.');
    } finally {
      setLoading(false);
    }
  }, [showNotice]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // Handle OAuth Redirect Callback Query Params (?connected=salesforce&status=success|error)
  useEffect(() => {
    const connectedProv = searchParams.get('connected');
    const cbStatus = searchParams.get('status');
    const cbMsg = searchParams.get('message');
    if (connectedProv === 'jira' && cbStatus === 'select_site') {
      setJiraSelection(searchParams.get('selection'));
      setSearchParams({}, { replace: true });
    } else if (connectedProv && cbStatus) {
      showNotice(
        cbStatus === 'success' ? 'success' : 'error',
        cbMsg || (cbStatus === 'success'
          ? `${connectedProv.toUpperCase()} connected successfully.`
          : `Failed to connect ${connectedProv}.`)
      );
      setSearchParams({}, { replace: true });
      loadData();
    }
  }, [searchParams, setSearchParams, showNotice, loadData]);

  const handleSaveProfile = async (e) => {
    e.preventDefault();
    setSavingProfile(true);
    try {
      const updated = await apiService.updateMyProfile({
        ...formState,
        preferences
      });
      setProfile(updated);
      window.dispatchEvent(new CustomEvent('profileUpdated', { detail: updated }));
      showNotice('success', 'Profile information and preferences saved.');
    } catch (err) {
      showNotice('error', err.message || 'Failed to save profile settings.');
    } finally {
      setSavingProfile(false);
    }
  };

  const handleRedirectConnect = async (provider, connectionId = null) => {
    if (provider === 'github') {
      navigate('/integrations');
      return;
    }
    setRedirectingProvider(provider);
    try {
      const res =
        provider === 'salesforce'
          ? await apiService.getSalesforceAuthorizeUrl(sfEnvChoice, connectionId, connectionId ? '' : sfAddress.trim())
          : await apiService.getJiraAuthorizeUrl(connectionId);

      if (res?.authorize_url) {
        window.location.href = res.authorize_url;
      } else {
        showNotice('error', `Authorization URL unavailable for ${provider}.`);
        setRedirectingProvider(null);
      }
    } catch (err) {
      showNotice('error', err.message || `Could not initiate ${provider} OAuth redirection.`);
      setRedirectingProvider(null);
    }
  };

  const handleTestConnector = async (provider) => {
    setTestingProvider(provider);
    try {
      const res = await apiService.testPlatformConnector(provider);
      if (res?.connected) {
        showNotice('success', `${provider.toUpperCase()} live connection verified successfully.`);
      } else {
        const reason =
          res?.health?.error_detail ||
          res?.health?.error ||
          res?.health?.sf_error_description ||
          res?.health?.message ||
          'Connection check returned disconnected.';
        showNotice('error', `${provider.toUpperCase()} health check failed: ${reason}`);
      }
      await loadData();
    } catch (err) {
      showNotice('error', err.message || `Failed to test ${provider} connection.`);
    } finally {
      setTestingProvider(null);
    }
  };

  const closeConfirmation = useCallback(() => setConfirmation(null), []);
  const closeSitePicker = useCallback(() => setJiraSelection(null), []);
  const closeOrgDialog = useCallback(() => setSfOrgDialogOpen(false), []);

  // Runs one action on a saved org or site, then reloads the cards.
  const runConnectionAction = async (id, action) => {
    setBusyConnectionId(id);
    try {
      const message = await action();
      if (message) showNotice('success', message);
    } catch (err) {
      showNotice('error', err.message || 'The connection could not be changed.');
    } finally {
      await loadData();
      setBusyConnectionId(null);
    }
  };

  const handleTestConnection = (connection) =>
    runConnectionAction(connection.id, async () => {
      const { connected, health } = await apiService.testSavedConnection(connection.id);
      if (connected) return `${connection.name} is reachable.`;
      const reason = health?.error_detail || health?.error || health?.sf_error_description || 'could not connect.';
      throw new Error(`${connection.name}: ${reason}`);
    });

  const handleRenameConnection = (connection, label) =>
    runConnectionAction(connection.id, async () => {
      await apiService.renameSavedConnection(connection.id, label);
    });

  const askMakeDefault = (provider, connection) => {
    const name = connection?.name || 'the .env credentials';
    setConfirmation({
      title: `Use ${name} for all tickets?`,
      message:
        provider === 'salesforce'
          ? 'Every ticket will read from and change this org. Plans prepared for the current org can no longer be approved until you switch back.'
          : 'The queue will show only this site. Tickets from the current site are kept and come back when you switch back. A project whose key is already used by another saved site, such as KAN, will not be imported.',
      confirmLabel: 'Make default',
      onConfirm: () =>
        runConnectionAction(connection?.id || null, async () => {
          await apiService.setDefaultConnection(provider, connection?.id || null);
          return `Tickets now use ${name}.`;
        })
    });
  };

  const askDisconnect = (card, connection) => {
    const fallback = card.env_available
      ? 'Tickets will use the .env credentials.'
      : 'Tickets will have nothing to connect to.';
    setConfirmation({
      title: `Disconnect ${connection.name}?`,
      message: `Its saved credentials will be deleted.${connection.is_default ? ` It is the default. ${fallback}` : ''}`,
      confirmLabel: 'Disconnect',
      onConfirm: () =>
        runConnectionAction(connection.id, async () => {
          await apiService.disconnectSavedConnection(connection.id);
          return `${connection.name} disconnected.`;
        })
    });
  };

  const handleAddConnection = (card) => {
    if (card.provider === 'salesforce' && card.connections?.length > 0) {
      setSfOrgDialogOpen(true);
    } else {
      handleRedirectConnect(card.provider);
    }
  };

  const handleJiraTokenSubmit = async (e) => {
    e.preventDefault();
    setSavingJiraToken(true);
    try {
      const res = await apiService.connectJiraWithToken(jiraTokenForm);
      showNotice('success', res.message);
      setJiraModalOpen(false);
      setJiraTokenForm({ site_url: '', email: '', api_token: '' });
      await loadData();
    } catch (err) {
      showNotice('error', err.message || 'Jira token verification failed.');
    } finally {
      setSavingJiraToken(false);
    }
  };

  const initials = (formState.full_name || profile?.username || 'AC')
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0].toUpperCase())
    .join('');

  if (loading && !profile) {
    return (
      <div className="flex items-center justify-center h-64 text-xs text-slate-500 font-medium">
        <RefreshCw className="w-4 h-4 animate-spin mr-2 text-purple-600" />
        Loading profile settings &amp; platform connectors...
      </div>
    );
  }

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200 font-sans pb-12">
      {/* Toast Notice */}
      {notice && (
        <div
          className={`fixed bottom-6 right-6 z-50 flex items-center gap-2.5 px-4 py-3 text-xs font-medium rounded-xl shadow-lg border animate-in slide-in-from-bottom-2 max-w-md ${
            notice.type === 'success'
              ? 'bg-emerald-950 text-emerald-50 border-emerald-700'
              : 'bg-rose-950 text-rose-50 border-rose-700'
          }`}
        >
          {notice.type === 'success' ? (
            <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
          ) : (
            <AlertCircle className="w-4 h-4 text-rose-400 shrink-0" />
          )}
          <span className="leading-snug">{notice.message}</span>
        </div>
      )}

      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs">
        <div className="space-y-1">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl lg:text-3xl font-extrabold text-slate-900 tracking-tight">
              Profile Settings
            </h1>
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-purple-50 text-purple-700 border border-purple-200/70">
              <Sparkles className="w-3 h-3" />
              {profile?.role_label || 'Administrator'}
            </span>
          </div>
          <p className="text-xs text-slate-500">
            Manage your general account information, inspect role permissions, and connect Salesforce, Jira, or GitHub workspaces.
          </p>
        </div>

        <button
          type="button"
          onClick={loadData}
          className="inline-flex items-center gap-1.5 bg-white hover:bg-slate-50 text-slate-700 border border-slate-200 px-3.5 py-2 rounded-xl text-xs font-semibold shadow-xs transition-colors cursor-pointer self-start md:self-auto"
        >
          <RefreshCw className={`w-3.5 h-3.5 text-slate-500 ${loading ? 'animate-spin' : ''}`} />
          Refresh Status
        </button>
      </div>

      {/* Section 1 & 2 Grid: Basic/General Info + Role & Access Authority */}
      <form onSubmit={handleSaveProfile} className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Card 1: Basic & General Information */}
        <div className="lg:col-span-2 bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between space-y-5">
          <div className="flex items-center justify-between pb-3 border-b border-slate-100">
            <div className="flex items-center gap-2">
              <User className="w-4 h-4 text-purple-600" />
              <h2 className="text-base font-bold text-slate-900">Basic &amp; General Information</h2>
            </div>
            <span className="text-[11px] font-mono text-slate-400">
              Tenant: {profile?.tenant_id || 'tenant_default'}
            </span>
          </div>

          {/* Identity Banner */}
          <div className="flex items-center gap-4 bg-slate-50/80 p-4 rounded-xl border border-slate-100">
            <div className="w-14 h-14 rounded-2xl bg-gradient-to-tr from-purple-600 to-indigo-600 text-white font-extrabold text-lg flex items-center justify-center shadow-xs shrink-0">
              {initials}
            </div>
            <div className="min-w-0 flex-1 space-y-1">
              <div className="text-sm font-bold text-slate-900 truncate">
                {formState.full_name || profile?.username}
              </div>
              <div className="flex items-center gap-3 flex-wrap text-xs text-slate-500">
                <span className="inline-flex items-center gap-1">
                  <Mail className="w-3.5 h-3.5 text-slate-400" />
                  {profile?.email}
                </span>
                <span className="inline-flex items-center gap-1 font-mono text-[11px] bg-white px-2 py-0.5 rounded border border-slate-200 text-slate-600">
                  ID: {profile?.id}
                </span>
              </div>
            </div>
          </div>

          {/* Form Fields */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                Full Name
              </label>
              <input
                type="text"
                required
                value={formState.full_name}
                onChange={(e) => setFormState((prev) => ({ ...prev, full_name: e.target.value }))}
                className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs text-slate-900 bg-white focus:outline-hidden focus:ring-2 focus:ring-purple-500/30 focus:border-purple-500"
                placeholder="Enter full name"
              />
            </div>

            <div>
              <label className="block text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                Job Title / Designation
              </label>
              <input
                type="text"
                value={formState.job_title}
                onChange={(e) => setFormState((prev) => ({ ...prev, job_title: e.target.value }))}
                className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs text-slate-900 bg-white focus:outline-hidden focus:ring-2 focus:ring-purple-500/30 focus:border-purple-500"
                placeholder="e.g. Support Operations Lead"
              />
            </div>

            <div>
              <label className="block text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                Department / Team
              </label>
              <div className="relative">
                <Building2 className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={formState.department}
                  onChange={(e) => setFormState((prev) => ({ ...prev, department: e.target.value }))}
                  className="w-full pl-8 pr-3 py-2 rounded-xl border border-slate-200 text-xs text-slate-900 bg-white focus:outline-hidden focus:ring-2 focus:ring-purple-500/30 focus:border-purple-500"
                  placeholder="Cloud Operations & Support"
                />
              </div>
            </div>

            <div>
              <label className="block text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                Time Zone
              </label>
              <div className="relative">
                <Clock className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                <select
                  value={formState.timezone}
                  onChange={(e) => setFormState((prev) => ({ ...prev, timezone: e.target.value }))}
                  className="w-full pl-8 pr-3 py-2 rounded-xl border border-slate-200 text-xs text-slate-900 bg-white focus:outline-hidden focus:ring-2 focus:ring-purple-500/30 focus:border-purple-500"
                >
                  {TIMEZONE_OPTIONS.map((tz) => (
                    <option key={tz} value={tz}>
                      {tz}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="sm:col-span-2">
              <label className="block text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                Mapped Salesforce Profile Name
              </label>
              <input
                type="text"
                value={formState.salesforce_profile_name}
                onChange={(e) =>
                  setFormState((prev) => ({ ...prev, salesforce_profile_name: e.target.value }))
                }
                className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs text-slate-900 bg-white focus:outline-hidden focus:ring-2 focus:ring-purple-500/30 focus:border-purple-500"
                placeholder="e.g. System Administrator"
              />
            </div>
          </div>

          {/* General Preferences Inline */}
          <div className="pt-3 border-t border-slate-100 space-y-3">
            <div className="flex items-center gap-2 text-xs font-bold text-slate-700">
              <Sliders className="w-3.5 h-3.5 text-purple-600" />
              General Workspace Preferences
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <label className="flex items-center gap-2 p-2.5 rounded-xl border border-slate-200/80 bg-slate-50/50 cursor-pointer">
                <input
                  type="checkbox"
                  checked={preferences.sse_alerts}
                  onChange={(e) =>
                    setPreferences((prev) => ({ ...prev, sse_alerts: e.target.checked }))
                  }
                  className="rounded text-purple-600 focus:ring-purple-500"
                />
                <span className="font-medium text-slate-700">Live SSE Alerts</span>
              </label>

              <label className="flex items-center gap-2 p-2.5 rounded-xl border border-slate-200/80 bg-slate-50/50 cursor-pointer">
                <input
                  type="checkbox"
                  checked={preferences.email_notifications}
                  onChange={(e) =>
                    setPreferences((prev) => ({ ...prev, email_notifications: e.target.checked }))
                  }
                  className="rounded text-purple-600 focus:ring-purple-500"
                />
                <span className="font-medium text-slate-700">Email Approval Alerts</span>
              </label>

            </div>
          </div>

          <div className="flex justify-end pt-2">
            <button
              type="submit"
              disabled={savingProfile}
              className="inline-flex items-center gap-1.5 bg-purple-600 hover:bg-purple-700 text-white px-4 py-2 rounded-xl text-xs font-bold shadow-xs transition-colors cursor-pointer disabled:opacity-50"
            >
              <Save className="w-3.5 h-3.5" />
              {savingProfile ? 'Saving...' : 'Save General Info'}
            </button>
          </div>
        </div>

        {/* Card 2: Role & Access Authority */}
        <div className="bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between space-y-5">
          <div className="space-y-4">
            <div className="flex items-center justify-between pb-3 border-b border-slate-100">
              <div className="flex items-center gap-2">
                <Shield className="w-4 h-4 text-purple-600" />
                <h2 className="text-base font-bold text-slate-900">Role &amp; Authority</h2>
              </div>
              <Lock className="w-3.5 h-3.5 text-slate-400" title="Server-enforced RBAC role" />
            </div>

            <div className="p-4 rounded-xl bg-purple-50/70 border border-purple-200/60 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-bold uppercase tracking-wider text-purple-700">
                  Assigned System Role
                </span>
                <span className="px-2.5 py-0.5 rounded-full text-[10px] font-extrabold uppercase bg-purple-600 text-white">
                  {profile?.role || 'operator'}
                </span>
              </div>
              <div className="text-sm font-bold text-slate-900">{profile?.role_label}</div>
              <p className="text-xs text-slate-600 leading-relaxed">{profile?.role_description}</p>
            </div>

            {/* Approval Tiers */}
            <div className="space-y-2">
              <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                Authorized Execution Tiers
              </span>
              <div className="flex items-center gap-2 flex-wrap">
                {['L1', 'L2', 'L3'].map((tier) => {
                  const allowed = (profile?.approval_tiers || []).includes(tier);
                  return (
                    <span
                      key={tier}
                      className={`px-2.5 py-1 rounded-lg text-xs font-bold border ${
                        allowed
                          ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                          : 'bg-slate-50 text-slate-400 border-slate-200'
                      }`}
                    >
                      {allowed ? '✓' : '—'} Tier {tier}
                    </span>
                  );
                })}
              </div>
            </div>

            {/* Permissions Checklist */}
            <div className="space-y-2 pt-2 border-t border-slate-100">
              <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                Capability Matrix
              </span>
              <div className="space-y-2 text-xs">
                {[
                  { key: 'execute_l1_autonomous', label: 'Execute L1 Autonomous Actions' },
                  { key: 'approve_l2_l3', label: 'Approve L2 / L3 Gated Plans' },
                  { key: 'manage_connectors', label: 'Connect & Disconnect Platforms' },
                  { key: 'manage_repositories', label: 'Manage Code Repositories' },
                  { key: 'view_audit_logs', label: 'View Audit & Execution Logs' }
                ].map((item) => {
                  const granted = Boolean(profile?.permissions?.[item.key]);
                  return (
                    <div
                      key={item.key}
                      className="flex items-center justify-between py-1 px-2 rounded-lg bg-slate-50/70"
                    >
                      <span className="text-slate-700 font-medium">{item.label}</span>
                      {granted ? (
                        <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
                      ) : (
                        <XCircle className="w-4 h-4 text-slate-300 shrink-0" />
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>

          <p className="text-[11px] text-slate-400 pt-2 border-t border-slate-100">
            Role assignments are enforced server-side via JWT / API-Key identity.
          </p>
        </div>
      </form>

      {/* Section 3: Platform Connectors & Redirect Actions */}
      <div className="bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-4 border-b border-slate-100">
          <div>
            <div className="flex items-center gap-2">
              <Plug className="w-5 h-5 text-purple-600" />
              <h2 className="text-lg font-bold text-slate-900">
                Connected Platforms &amp; OAuth Connectors
              </h2>
            </div>
            <p className="text-xs text-slate-500 mt-0.5">
              Connect or redirect directly to Salesforce, Jira Cloud, or GitHub to authorize workspace automation.
            </p>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
          {connectors.map((conn) => {
            const isSF = conn.provider === 'salesforce';
            const isJira = conn.provider === 'jira';
            const isGH = conn.provider === 'github';
            const isConnected = Boolean(conn.connected);
            const canManage = isSF
              ? profile?.role === 'admin'
              : ['approver', 'admin'].includes(profile?.role);
            const canReconnect = isSF ? canManage : ['operator', 'approver', 'admin'].includes(profile?.role);

            return (
              <div
                key={conn.provider}
                className="rounded-2xl border border-slate-200/90 p-5 flex flex-col justify-between space-y-4 hover:border-purple-300 transition-all bg-slate-50/30"
              >
                <div className="space-y-3">
                  {/* Card Top Header */}
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2.5">
                      <div
                        className={`w-9 h-9 rounded-xl flex items-center justify-center shrink-0 ${
                          isSF
                            ? 'bg-sky-100 text-sky-700'
                            : isJira
                            ? 'bg-blue-100 text-blue-700'
                            : 'bg-slate-900 text-white'
                        }`}
                      >
                        {isSF ? (
                          <Cloud className="w-4 h-4" />
                        ) : isJira ? (
                          <Globe className="w-4 h-4" />
                        ) : (
                          <GitBranch className="w-4 h-4" />
                        )}
                      </div>
                      <div>
                        <h3 className="text-sm font-bold text-slate-900">{conn.display_name}</h3>
                        <span className="text-[10px] font-mono uppercase text-slate-400">
                          {conn.source === 'environment_config'
                            ? 'Configured via .env'
                            : conn.auth_method || 'oauth2'}
                        </span>
                      </div>
                    </div>

                    <span
                      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold border shrink-0 ${
                        isConnected
                          ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                          : 'bg-slate-100 text-slate-600 border-slate-200'
                      }`}
                    >
                      <span
                        className={`w-1.5 h-1.5 rounded-full ${
                          isConnected ? 'bg-emerald-600' : 'bg-slate-400'
                        }`}
                      />
                      {conn.status === 'connected_env'
                        ? 'Active (.env)'
                        : conn.status === 'error'
                        ? 'Needs attention'
                        : isConnected
                        ? 'Connected'
                        : 'Not Connected'}
                    </span>
                  </div>

                  {/* Connection Metadata */}
                  <div className="space-y-1.5 text-xs bg-white p-3 rounded-xl border border-slate-200/70">
                    <div className="flex justify-between gap-2">
                      <span className="text-slate-400">Instance / Site:</span>
                      <span className="font-mono text-slate-700 truncate max-w-[170px]" title={conn.instance_url || ''}>
                        {conn.instance_url || '—'}
                      </span>
                    </div>
                    <div className="flex justify-between gap-2">
                      <span className="text-slate-400">Account / Org:</span>
                      <span className="font-medium text-slate-700 truncate max-w-[170px]">
                        {conn.external_account_email || conn.external_org_name || '—'}
                      </span>
                    </div>
                    <div className="flex justify-between gap-2">
                      <span className="text-slate-400">Environment:</span>
                      <span className="font-mono uppercase text-[11px] font-semibold text-purple-700">
                        {conn.environment || 'cloud'}
                      </span>
                    </div>
                  </div>

                  {!isGH && (
                    <SavedConnections
                      card={conn}
                      canManage={canManage}
                      canReconnect={canReconnect}
                      busyId={busyConnectionId}
                      onMakeDefault={(c) => askMakeDefault(conn.provider, c)}
                      onTest={handleTestConnection}
                      onReconnect={(c) => handleRedirectConnect(conn.provider, c.id)}
                      onRename={handleRenameConnection}
                      onDisconnect={(c) => askDisconnect(conn, c)}
                    />
                  )}

                  {/* Salesforce Sandbox / Production selector */}
                  {isSF && (
                    <div className="space-y-2">
                      <label className="flex items-center justify-between gap-2 text-xs px-1">
                        <span className="text-slate-500 font-medium shrink-0">New org type:</span>
                        <select
                          value={sfEnvChoice}
                          onChange={(e) => setSfEnvChoice(e.target.value)}
                          className="min-w-0 px-2 py-1 rounded-lg border border-slate-200 bg-white text-xs font-semibold text-slate-800"
                        >
                          <option value="production">Production or Developer</option>
                          <option value="sandbox">Sandbox</option>
                        </select>
                      </label>
                      <label className="block text-xs px-1 space-y-1">
                        <span className="text-slate-500 font-medium">Org address (optional)</span>
                        <input
                          value={sfAddress}
                          onChange={(e) => setSfAddress(e.target.value)}
                          placeholder="yourcompany.my.salesforce.com"
                          className="w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs text-slate-800"
                        />
                        <span className="block text-[11px] text-slate-500">
                          Opens that org&apos;s own login page. Use it if the general Salesforce login rejects you.
                        </span>
                      </label>
                    </div>
                  )}
                </div>

                {/* Action Buttons */}
                <div className="space-y-2 pt-2 border-t border-slate-200/70">
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => (isGH ? handleRedirectConnect(conn.provider) : handleAddConnection(conn))}
                      disabled={redirectingProvider === conn.provider}
                      className="flex-1 inline-flex items-center justify-center gap-1.5 bg-purple-600 hover:bg-purple-700 text-white px-3 py-2 rounded-xl text-xs font-bold shadow-xs transition-colors cursor-pointer disabled:opacity-50"
                    >
                      <ExternalLink className="w-3.5 h-3.5" />
                      {redirectingProvider === conn.provider
                        ? 'Redirecting...'
                        : isGH
                        ? 'Open GitHub Integrations'
                        : `Add ${isSF ? 'Salesforce org' : 'Jira site'}`}
                    </button>

                    <button
                      type="button"
                      onClick={() => handleTestConnector(conn.provider)}
                      disabled={testingProvider === conn.provider}
                      title="Verify live connectivity"
                      className="inline-flex items-center justify-center gap-1 bg-white hover:bg-slate-100 text-slate-700 border border-slate-200 px-3 py-2 rounded-xl text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50"
                    >
                      <RefreshCw
                        className={`w-3.5 h-3.5 ${testingProvider === conn.provider ? 'animate-spin' : ''}`}
                      />
                      Test
                    </button>
                  </div>

                  {/* Secondary Jira Token or Disconnect controls */}
                  <div className="flex items-center justify-between gap-2">
                    {isJira && (
                      <button
                        type="button"
                        onClick={() => setJiraModalOpen(true)}
                        className="inline-flex items-center gap-1 text-[11px] font-semibold text-purple-700 hover:text-purple-900 cursor-pointer"
                      >
                        <KeyRound className="w-3 h-3" />
                        Connect via API Token
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {confirmation && <ConfirmDialog {...confirmation} onClose={closeConfirmation} />}
      {jiraSelection && (
        <JiraSitePicker
          selection={jiraSelection}
          onClose={closeSitePicker}
          onSaved={(message) => {
            setJiraSelection(null);
            showNotice('success', message);
            loadData();
          }}
        />
      )}
      {sfOrgDialogOpen && (
        <SalesforceOrgDialog
          environment={sfEnvChoice}
          onClose={closeOrgDialog}
          onSignIn={() => handleRedirectConnect('salesforce')}
        />
      )}

      {/* Jira API Token Connection Modal */}
      {jiraModalOpen && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-slate-200 shadow-xl w-full max-w-md p-6 space-y-4">
            <div className="flex items-center justify-between pb-3 border-b border-slate-100">
              <div className="flex items-center gap-2">
                <KeyRound className="w-4 h-4 text-purple-600" />
                <h3 className="text-base font-bold text-slate-900">Connect Jira Cloud via API Token</h3>
              </div>
              <button
                type="button"
                onClick={() => setJiraModalOpen(false)}
                className="text-slate-400 hover:text-slate-600 text-xs font-bold cursor-pointer"
              >
                ✕
              </button>
            </div>

            <form onSubmit={handleJiraTokenSubmit} className="space-y-3">
              <div>
                <label className="block text-[11px] font-bold uppercase text-slate-500 mb-1">
                  Jira Site URL
                </label>
                <input
                  type="url"
                  required
                  placeholder="https://your-company.atlassian.net"
                  value={jiraTokenForm.site_url}
                  onChange={(e) => setJiraTokenForm((p) => ({ ...p, site_url: e.target.value }))}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs text-slate-900"
                />
              </div>

              <div>
                <label className="block text-[11px] font-bold uppercase text-slate-500 mb-1">
                  Atlassian Account Email
                </label>
                <input
                  type="email"
                  required
                  placeholder="admin@your-company.com"
                  value={jiraTokenForm.email}
                  onChange={(e) => setJiraTokenForm((p) => ({ ...p, email: e.target.value }))}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs text-slate-900"
                />
              </div>

              <div>
                <label className="block text-[11px] font-bold uppercase text-slate-500 mb-1">
                  Atlassian API Token
                </label>
                <input
                  type="password"
                  required
                  placeholder="ATATT3x..."
                  value={jiraTokenForm.api_token}
                  onChange={(e) => setJiraTokenForm((p) => ({ ...p, api_token: e.target.value }))}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs text-slate-900"
                />
                <p className="mt-1.5 text-[11px] text-slate-500 leading-relaxed">
                  <a
                    href="https://id.atlassian.com/manage-profile/security/api-tokens"
                    target="_blank"
                    rel="noreferrer"
                    className="font-semibold text-purple-700 hover:text-purple-900"
                  >
                    Create a token at Atlassian
                  </a>
                  . Choose &ldquo;Create API token&rdquo;, not the one with scopes, and copy it before closing the page.
                </p>
              </div>

              <div className="flex items-center justify-end gap-2 pt-3">
                <button
                  type="button"
                  onClick={() => setJiraModalOpen(false)}
                  className="px-3.5 py-2 rounded-xl border border-slate-200 text-xs font-semibold text-slate-600 hover:bg-slate-50 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingJiraToken}
                  className="px-4 py-2 rounded-xl bg-purple-600 hover:bg-purple-700 text-white text-xs font-bold cursor-pointer disabled:opacity-50"
                >
                  {savingJiraToken ? 'Verifying...' : 'Verify & Save Connector'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
