import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  RefreshCw,
  Search,
  CheckCircle2,
  AlertTriangle,
  Trash2,
  Layers,
  X,
  Link2,
  Ban,
  ExternalLink,
  KeyRound,
} from 'lucide-react';
import { apiService } from '../services/apiService';
import { useAuth } from '../context/AuthContext';
import { GitHubLinkDialog } from '../components/github/GitHubLinkDialog';
import { SavedConnections } from '../components/profile/SavedConnections';
import { ConfirmDialog, JiraSitePicker } from '../components/profile/ConnectionDialogs';

export function GitHubIntegrationPage() {
  const { user: authUser } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();

  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [testingProvider, setTestingProvider] = useState(null);
  const [busyConnectionId, setBusyConnectionId] = useState(null);
  const [statusInfo, setStatusInfo] = useState(null);
  const [installations, setInstallations] = useState([]);
  const [repositories, setRepositories] = useState([]);
  const [connectors, setConnectors] = useState([]);
  const [sfEnvChoice, setSfEnvChoice] = useState('sandbox');
  const [sfOrgDomain, setSfOrgDomain] = useState('');

  // Search & Filter state
  const [searchQuery, setSearchQuery] = useState('');
  const [activeFilter, setActiveFilter] = useState('all'); // 'all' | 'active' | 'inactive'

  // Jira Project Mapping state
  const [selectedProjectKey, setSelectedProjectKey] = useState('');
  const [availableProjects, setAvailableProjects] = useState([]);
  const [projectMappings, setProjectMappings] = useState([]);
  const [mappingsLoading, setMappingsLoading] = useState(false);

  // Drawers & Dialogs
  const [addMappingDrawerOpen, setAddMappingDrawerOpen] = useState(false);
  const [githubSelection, setGithubSelection] = useState(null);
  const [jiraSelection, setJiraSelection] = useState(null);
  const [confirmation, setConfirmation] = useState(null);
  const [jiraTokenModalOpen, setJiraTokenModalOpen] = useState(false);
  const [jiraTokenForm, setJiraTokenForm] = useState({ site_url: '', email: '', api_token: '' });
  const [savingJiraToken, setSavingJiraToken] = useState(false);
  const [notification, setNotification] = useState(null);
  const popupRef = React.useRef(null);
  const pollIntervalRef = React.useRef(null);

  // Mapping Form State
  const [newMappingRepoId, setNewMappingRepoId] = useState('');
  const [newMappingBranchRule, setNewMappingBranchRule] = useState('agentic/{ticket_id}_{plan_hash}');

  const showNotification = useCallback((type, message) => {
    setNotification({ type, message });
    setTimeout(() => setNotification(null), 5000);
  }, []);

  const loadAllData = useCallback(async () => {
    setLoading(true);
    try {
      const [statusRes, instRes, repoRes, projRes, connRes] = await Promise.all([
        apiService.getGitHubIntegrationStatus().catch(() => null),
        apiService.getGitHubInstallations().catch(() => ({ installations: [] })),
        apiService.getTenantRepositories().catch(() => ({ repositories: [] })),
        apiService.getProjects().catch(() => []),
        apiService.getPlatformConnectors().catch(() => ({ connectors: [] })),
      ]);

      setStatusInfo(statusRes);
      setInstallations(instRes?.installations || []);
      setRepositories(repoRes?.repositories || []);
      setConnectors(connRes?.connectors || []);

      if (projRes && Array.isArray(projRes) && projRes.length > 0) {
        setAvailableProjects(projRes);
        const firstKey = projRes[0].key || projRes[0].jira_project_key || projRes[0].id || '';
        if (firstKey) {
          setSelectedProjectKey((prev) => prev || firstKey);
        }
      }
    } catch (err) {
      showNotification('error', `Failed to load integration data: ${err.message}`);
    } finally {
      setLoading(false);
    }
  }, [showNotification]);

  const loadProjectMappings = useCallback(async (projectKey) => {
    if (!projectKey) return;
    setMappingsLoading(true);
    try {
      const res = await apiService.getProjectRepositoryMappings(projectKey.trim().toUpperCase());
      setProjectMappings(res?.mappings || []);
    } catch {
      setProjectMappings([]);
    } finally {
      setMappingsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAllData();
  }, [loadAllData]);

  useEffect(() => {
    if (selectedProjectKey) {
      loadProjectMappings(selectedProjectKey);
    }
  }, [selectedProjectKey, loadProjectMappings]);

  // OAuth callback handling for Jira / Salesforce / GitHub
  useEffect(() => {
    const connectedProv = searchParams.get('connected');
    const cbStatus = searchParams.get('status');
    const cbMsg = searchParams.get('message');
    if (connectedProv === 'jira' && cbStatus === 'select_site') {
      setJiraSelection(searchParams.get('selection'));
      setSearchParams({}, { replace: true });
    } else if (connectedProv && cbStatus) {
      showNotification(
        cbStatus === 'success' ? 'success' : 'error',
        cbMsg ||
          (cbStatus === 'success'
            ? `${connectedProv.toUpperCase()} connected successfully.`
            : `Failed to connect ${connectedProv}.`)
      );
      setSearchParams({}, { replace: true });
      loadAllData();
    }
  }, [searchParams, setSearchParams, showNotification, loadAllData]);

  const startGitHubLink = useCallback(async () => {
    try {
      window.location.href = (await apiService.startGitHubLink()).authorize_url;
    } catch (err) {
      showNotification('error', err.message || 'GitHub sign-in could not be started.');
    }
  }, [showNotification]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('github_error')) showNotification('error', params.get('github_error'));
    if (params.get('github_select')) setGithubSelection(params.get('github_select'));
    if (params.get('github_error') || params.get('github_select')) {
      window.history.replaceState({}, document.title, window.location.pathname);
    }
  }, [showNotification]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const installationId = params.get('installation_id');
    const setupAction = params.get('setup_action') || 'install';
    const stateParam = params.get('state');

    if (installationId) {
      const idNum = parseInt(installationId, 10);
      if (window.opener && !window.opener.closed) {
        try {
          window.opener.postMessage({ type: 'GITHUB_INSTALL_SUCCESS', installationId: idNum }, '*');
          window.close();
          return;
        } catch (_) {}
      }

      const runCallback = async () => {
        window.history.replaceState({}, document.title, window.location.pathname);
        const status = await apiService.getGitHubIntegrationStatus().catch(() => null);
        if (status?.user_auth_ready) {
          await startGitHubLink();
          return;
        }
        try {
          const res = await apiService.completeGitHubInstallationCallback(idNum, setupAction, stateParam);
          showNotification('success', res.message || 'GitHub App connected and repositories synchronized.');
          await loadAllData();
          if (selectedProjectKey) await loadProjectMappings(selectedProjectKey);
        } catch (err) {
          showNotification('error', `Failed to connect installation: ${err.message}`);
        }
      };
      runCallback();
    }
  }, [loadAllData, selectedProjectKey, loadProjectMappings, startGitHubLink, showNotification]);

  useEffect(() => {
    return () => {
      if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
    };
  }, []);

  const handleLaunchGitHubInstall = (e) => {
    if (e) e.preventDefault();
    if (statusInfo?.user_auth_ready) {
      startGitHubLink();
      return;
    }
    if (!statusInfo?.may_link_by_number) {
      showNotification('error', 'GitHub sign-in is not set up on this server. Ask the platform administrator.');
      return;
    }
    const slug = statusInfo?.app_slug || 'ams-code-engineering';
    const installUrl = `https://github.com/apps/${slug}/installations/new?state=tenant_default`;
    const popup = window.open(installUrl, 'GitHubAppInstallWindow', 'width=850,height=850,scrollbars=yes');
    if (!popup) {
      window.location.href = installUrl;
      return;
    }
    popupRef.current = popup;
  };

  const handleSyncGitHub = async () => {
    if (installations.length === 0) {
      await loadAllData();
      showNotification('info', 'Refreshed GitHub App status.');
      return;
    }
    setSyncing(true);
    try {
      const res = await apiService.syncGitHubInstallation(installations[0].installation_id);
      showNotification('success', res.message || 'Repositories synchronized successfully.');
      await loadAllData();
      if (selectedProjectKey) await loadProjectMappings(selectedProjectKey);
    } catch (err) {
      showNotification('error', `Sync failed: ${err.message}`);
    } finally {
      setSyncing(false);
    }
  };

  const handleTestProvider = async (provider) => {
    setTestingProvider(provider);
    try {
      const res = await apiService.testPlatformConnector(provider);
      showNotification(
        res?.connected !== false ? 'success' : 'error',
        res?.message || `${provider} connection verified.`
      );
    } catch (err) {
      showNotification('error', err.message || `Failed to test ${provider} connection.`);
    } finally {
      setTestingProvider(null);
    }
  };

  const handleConnectSalesforce = async (connectionId = null) => {
    try {
      const env = sfEnvChoice === 'developer' ? 'production' : sfEnvChoice;
      const res = await apiService.getSalesforceAuthorizeUrl(env, connectionId, sfOrgDomain);
      if (res?.authorize_url) {
        window.location.href = res.authorize_url;
      }
    } catch (err) {
      showNotification('error', err.message || 'Could not start Salesforce OAuth.');
    }
  };

  const handleConnectJira = async (connectionId = null) => {
    try {
      const res = await apiService.getJiraAuthorizeUrl(connectionId);
      if (res?.authorize_url) {
        window.location.href = res.authorize_url;
      }
    } catch (err) {
      showNotification('error', err.message || 'Could not start Jira OAuth.');
    }
  };

  // SavedConnections handlers
  const handleMakeDefault = async (provider, connection) => {
    setBusyConnectionId(connection.id);
    try {
      await apiService.setDefaultConnection(provider, connection.id);
      showNotification('success', `${connection.name} is now the default.`);
      await loadAllData();
    } catch (err) {
      showNotification('error', err.message || 'Could not set default connection.');
    } finally {
      setBusyConnectionId(null);
    }
  };

  const handleTestSavedConnection = async (connection) => {
    setBusyConnectionId(connection.id);
    try {
      const res = await apiService.testSavedConnection(connection.id);
      showNotification(res?.ok !== false ? 'success' : 'error', res?.message || `${connection.name} verified.`);
      await loadAllData();
    } catch (err) {
      showNotification('error', err.message || `Test failed for ${connection.name}.`);
    } finally {
      setBusyConnectionId(null);
    }
  };

  const handleRenameSavedConnection = async (connection, label) => {
    setBusyConnectionId(connection.id);
    try {
      await apiService.renameSavedConnection(connection.id, label);
      await loadAllData();
    } catch (err) {
      showNotification('error', err.message || 'Rename failed.');
    } finally {
      setBusyConnectionId(null);
    }
  };

  const handleDisconnectSavedConnection = (connection) => {
    setConfirmation({
      title: `Disconnect ${connection.name}?`,
      message: 'Tickets using this site or org will stop syncing until reconnected.',
      confirmLabel: 'Disconnect',
      onConfirm: async () => {
        setConfirmation(null);
        setBusyConnectionId(connection.id);
        try {
          await apiService.disconnectSavedConnection(connection.id);
          showNotification('success', `Disconnected ${connection.name}.`);
          await loadAllData();
        } catch (err) {
          showNotification('error', err.message || 'Disconnect failed.');
        } finally {
          setBusyConnectionId(null);
        }
      },
    });
  };

  const handleSaveJiraToken = async (e) => {
    e.preventDefault();
    setSavingJiraToken(true);
    try {
      await apiService.connectJiraWithToken(jiraTokenForm);
      showNotification('success', 'Jira API token saved and connected.');
      setJiraTokenModalOpen(false);
      setJiraTokenForm({ site_url: '', email: '', api_token: '' });
      await loadAllData();
    } catch (err) {
      showNotification('error', err.message || 'Failed to save Jira API token.');
    } finally {
      setSavingJiraToken(false);
    }
  };

  const handleToggleRepoStatus = async (repo) => {
    try {
      const nextStatus = !repo.is_active;
      await apiService.updateRepositoryStatus(repo.id, nextStatus);
      showNotification('success', `Repository ${repo.repo_name} set to ${nextStatus ? 'Active' : 'Inactive'}.`);
      setRepositories((prev) => prev.map((r) => (r.id === repo.id ? { ...r, is_active: nextStatus } : r)));
      if (selectedProjectKey) await loadProjectMappings(selectedProjectKey);
    } catch (err) {
      showNotification('error', `Failed to update status: ${err.message}`);
    }
  };

  const handleCreateMapping = async (e) => {
    e.preventDefault();
    if (!newMappingRepoId || !selectedProjectKey) return;
    try {
      await apiService.createProjectRepositoryMapping(selectedProjectKey.trim().toUpperCase(), {
        repository_id: newMappingRepoId,
        is_primary: true,
        priority: 1,
        branch_mapping_rule: newMappingBranchRule || 'agentic/{ticket_id}_{plan_hash}',
        auto_pr_enabled: true,
        allow_multi_project_mapping: false,
      });
      showNotification('success', `Mapped repository to project ${selectedProjectKey.toUpperCase()}`);
      setAddMappingDrawerOpen(false);
      setNewMappingRepoId('');
      await loadProjectMappings(selectedProjectKey);
    } catch (err) {
      showNotification('error', `Mapping failed: ${err.message}`);
    }
  };

  const handleRemoveMapping = async (repoId) => {
    if (!window.confirm('Remove this project repository mapping?')) return;
    try {
      await apiService.removeProjectRepositoryMapping(selectedProjectKey.trim().toUpperCase(), repoId);
      showNotification('success', 'Mapping removed.');
      await loadProjectMappings(selectedProjectKey);
    } catch (err) {
      showNotification('error', err.message || 'Failed to remove mapping.');
    }
  };

  const sfConn = useMemo(
    () => connectors.find((c) => c.provider === 'salesforce') || null,
    [connectors]
  );
  const jiraConn = useMemo(
    () => connectors.find((c) => c.provider === 'jira') || null,
    [connectors]
  );
  const ghConn = useMemo(
    () => connectors.find((c) => c.provider === 'github') || null,
    [connectors]
  );

  const userRole = authUser?.role || 'admin';
  const canManageSF = userRole === 'admin';
  const canManageJira = ['approver', 'admin'].includes(userRole);
  const canReconnectJira = ['operator', 'approver', 'admin'].includes(userRole);

  const filteredRepos = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return repositories.filter((r) => {
      if (activeFilter === 'active' && !r.is_active) return false;
      if (activeFilter === 'inactive' && r.is_active) return false;
      if (q) {
        const name = (r.repo_name || r.full_name || '').toLowerCase();
        const owner = (r.owner || r.account_login || '').toLowerCase();
        const lang = (r.language || '').toLowerCase();
        if (!name.includes(q) && !owner.includes(q) && !lang.includes(q)) return false;
      }
      return true;
    });
  }, [repositories, searchQuery, activeFilter]);

  return (
    <div className="w-full max-w-[1440px] mx-auto space-y-6 pb-12 font-poppins">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-headline text-[24px] leading-[32px] font-semibold tracking-[-0.3px] text-rn-ink">
            Integrations
          </h1>
          <p className="text-[13px] leading-[18px] text-rn-ink-secondary mt-0.5">
            Manage connected Salesforce orgs, Jira Cloud workspaces, authorized GitHub repositories, and project mappings.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={loadAllData}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-[8px] bg-rn-surface text-rn-ink border border-rn-border hover:bg-rn-surface-muted text-[13px] font-medium transition-colors cursor-pointer"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
          <button
            type="button"
            onClick={() => setAddMappingDrawerOpen(true)}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-[8px] bg-rn-primary hover:bg-rn-primary-hover text-white text-[13px] font-medium transition-colors cursor-pointer"
          >
            <Link2 className="w-4 h-4" />
            <span>Add mapping</span>
          </button>
        </div>
      </div>

      {/* Notification Banner */}
      {notification && (
        <div
          className={`p-3.5 rounded-[10px] border text-[13px] font-medium flex items-center justify-between gap-3 ${
            notification.type === 'success'
              ? 'bg-rn-success-bg border-rn-success-border text-rn-success-text'
              : notification.type === 'error'
              ? 'bg-rn-danger-bg border-rn-danger-border text-rn-danger-text'
              : 'bg-rn-info-bg border-rn-info-border text-rn-info-text'
          }`}
        >
          <div className="flex items-center gap-2">
            {notification.type === 'success' ? (
              <CheckCircle2 className="w-4 h-4 shrink-0" />
            ) : (
              <AlertTriangle className="w-4 h-4 shrink-0" />
            )}
            <span>{notification.message}</span>
          </div>
          <button
            type="button"
            onClick={() => setNotification(null)}
            className="p-0.5 rounded hover:bg-white/60 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Connected Platforms & OAuth Connectors */}
      <section className="space-y-4">
        <div>
          <h2 className="text-[15px] font-semibold text-rn-ink">
            Connected Platforms &amp; OAuth Connectors
          </h2>
          <p className="text-[13px] text-rn-ink-secondary">
            Connect or redirect directly to Salesforce, Jira Cloud, or GitHub to authorize workspace automation.
          </p>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5 items-stretch">
          {/* Salesforce CRM */}
          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col justify-between gap-4">
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-3">
                  <span className="w-10 h-10 rounded-[8px] bg-rn-surface border border-rn-border flex items-center justify-center shrink-0">
                    <svg className="w-7 h-5" viewBox="0 0 48 34" fill="none" xmlns="http://www.w3.org/2000/svg">
                      <path
                        d="M19.9 4.5C21.6 2.7 24.1 1.6 26.8 1.6C31.3 1.6 35.1 4.7 36.1 8.9C37.2 8.4 38.4 8.1 39.7 8.1C44.2 8.1 47.8 11.7 47.8 16.2C47.8 20.6 44.3 24.2 39.9 24.3C39.2 24.3 38.6 24.3 37.9 24.1C36.7 26.6 34.1 28.3 31.1 28.3C29.8 28.3 28.6 28 27.6 27.4C26.2 30.3 23.2 32.3 19.7 32.3C15.9 32.3 12.7 29.8 11.6 26.4C10.9 26.6 10.2 26.7 9.5 26.7C4.5 26.7 0.5 22.7 0.5 17.7C0.5 13.7 3.1 10.3 6.7 9.1C6.5 8.3 6.4 7.5 6.4 6.7C6.4 2.5 9.8 -0.9 14 -0.9C16.5 -0.9 18.6 0.3 19.9 2.1V4.5Z"
                        transform="translate(0 1)"
                        fill="#00A1E0"
                      />
                    </svg>
                  </span>
                  <div>
                    <h3 className="text-[15px] font-semibold text-rn-ink">Salesforce CRM</h3>
                    <p className="text-[11px] font-medium text-rn-ink-secondary uppercase tracking-wider">
                      {sfConn?.auth_mode || 'Configured via .env'}
                    </p>
                  </div>
                </div>
                <span
                  className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-[6px] border text-[12px] font-medium shrink-0 ${
                    sfConn?.connected
                      ? 'bg-rn-success-bg text-rn-success-text border-rn-success-border'
                      : 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border'
                  }`}
                >
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  <span>{sfConn?.connected ? 'Connected' : 'Not connected'}</span>
                </span>
              </div>

              <div className="p-3 rounded-[8px] bg-rn-surface-muted border border-rn-border space-y-1.5 text-[12px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-rn-ink-variant shrink-0">Instance / Site:</span>
                  <span className="font-sourcecode text-rn-ink truncate">
                    {sfConn?.instance_url || '—'}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-rn-ink-variant shrink-0">Account / Org:</span>
                  <span className="text-rn-ink truncate">
                    {sfConn?.account_email || sfConn?.username || '—'}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-rn-ink-variant shrink-0">Environment:</span>
                  <span className="text-[11px] font-semibold text-rn-primary uppercase">
                    {sfConn?.environment || 'Cloud'}
                  </span>
                </div>
              </div>

              <div className="flex items-center justify-between gap-2">
                <label htmlFor="sf-org-type" className="text-[12px] font-medium text-rn-ink-variant shrink-0">
                  New org type:
                </label>
                <select
                  id="sf-org-type"
                  value={sfEnvChoice}
                  onChange={(e) => setSfEnvChoice(e.target.value)}
                  className="flex-1 min-w-0 px-2.5 py-1.5 rounded-[8px] bg-rn-surface border border-rn-border text-[12px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer"
                >
                  <option value="sandbox">Sandbox (test.salesforce.com)</option>
                  <option value="production">Production (login.salesforce.com)</option>
                  <option value="developer">Developer Edition (login.salesforce.com)</option>
                </select>
              </div>

              <div className="space-y-1">
                <label htmlFor="sf-org-domain" className="block text-[12px] font-medium text-rn-ink-variant">
                  Org address (optional)
                </label>
                <input
                  id="sf-org-domain"
                  type="text"
                  value={sfOrgDomain}
                  onChange={(e) => setSfOrgDomain(e.target.value)}
                  placeholder="yourcompany.my.salesforce.com"
                  className="w-full px-3 py-1.5 rounded-[8px] bg-rn-surface border border-rn-border text-[12px] text-rn-ink placeholder:text-rn-ink-secondary focus:border-rn-primary focus:outline-none"
                />
                <p className="text-[11px] text-rn-ink-secondary leading-snug">
                  Opens that org&apos;s own login page. Use it if the general Salesforce login rejects you.
                </p>
              </div>

              {sfConn && (
                <SavedConnections
                  card={sfConn}
                  canManage={canManageSF}
                  canReconnect={canManageSF}
                  busyId={busyConnectionId}
                  onMakeDefault={(c) => handleMakeDefault('salesforce', c)}
                  onTest={handleTestSavedConnection}
                  onReconnect={(c) => handleConnectSalesforce(c.id)}
                  onRename={handleRenameSavedConnection}
                  onDisconnect={handleDisconnectSavedConnection}
                />
              )}
            </div>

            <div className="flex items-center gap-2 pt-1">
              <button
                type="button"
                onClick={() => handleConnectSalesforce()}
                className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-[8px] bg-rn-ink text-white hover:bg-rn-ink-variant text-[13px] font-medium cursor-pointer transition-colors"
              >
                <ExternalLink className="w-4 h-4" />
                <span>Add Salesforce org</span>
              </button>
              <button
                type="button"
                disabled={testingProvider === 'salesforce'}
                onClick={() => handleTestProvider('salesforce')}
                className="inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-rn-ink hover:bg-rn-surface-muted text-[13px] font-medium cursor-pointer disabled:opacity-50"
              >
                <RefreshCw className={`w-4 h-4 ${testingProvider === 'salesforce' ? 'animate-spin' : ''}`} />
                <span>Test</span>
              </button>
            </div>
          </div>

          {/* Jira Cloud (Atlassian) */}
          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col justify-between gap-4">
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-3">
                  <span className="w-10 h-10 rounded-[8px] bg-rn-surface border border-rn-border flex items-center justify-center shrink-0">
                    <svg className="w-5 h-5" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
                      <path
                        d="M22.7 11.1L12.9 1.3L12 0.4L4.6 7.8L1.3 11.1C0.8 11.6 0.8 12.4 1.3 12.9L8.1 19.7L12 23.6L19.4 16.2L19.6 16L22.7 12.9C23.2 12.4 23.2 11.6 22.7 11.1ZM12 15.6L8.4 12L12 8.4L15.6 12L12 15.6Z"
                        fill="#2684FF"
                      />
                    </svg>
                  </span>
                  <div>
                    <h3 className="text-[15px] font-semibold text-rn-ink">Jira Cloud (Atlassian)</h3>
                    <p className="text-[11px] font-medium text-rn-ink-secondary uppercase tracking-wider">
                      {jiraConn?.auth_mode || 'OAuth2'}
                    </p>
                  </div>
                </div>
                <span
                  className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-[6px] border text-[12px] font-medium shrink-0 ${
                    jiraConn?.connected
                      ? 'bg-rn-success-bg text-rn-success-text border-rn-success-border'
                      : 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border'
                  }`}
                >
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  <span>{jiraConn?.connected ? 'Connected' : 'Not connected'}</span>
                </span>
              </div>

              <div className="p-3 rounded-[8px] bg-rn-surface-muted border border-rn-border space-y-1.5 text-[12px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-rn-ink-variant shrink-0">Instance / Site:</span>
                  <span className="font-sourcecode text-rn-ink truncate">
                    {jiraConn?.instance_url || jiraConn?.site_url || '—'}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-rn-ink-variant shrink-0">Account / Org:</span>
                  <span className="text-rn-ink truncate">
                    {jiraConn?.account_email || jiraConn?.username || '—'}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-rn-ink-variant shrink-0">Environment:</span>
                  <span className="text-[11px] font-semibold text-rn-primary uppercase">
                    {jiraConn?.environment || 'Cloud'}
                  </span>
                </div>
              </div>

              {jiraConn && (
                <SavedConnections
                  card={jiraConn}
                  canManage={canManageJira}
                  canReconnect={canReconnectJira}
                  busyId={busyConnectionId}
                  onMakeDefault={(c) => handleMakeDefault('jira', c)}
                  onTest={handleTestSavedConnection}
                  onReconnect={(c) => handleConnectJira(c.id)}
                  onRename={handleRenameSavedConnection}
                  onDisconnect={handleDisconnectSavedConnection}
                />
              )}
            </div>

            <div className="space-y-2 pt-1">
              <button
                type="button"
                onClick={() => setJiraTokenModalOpen(true)}
                className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-primary hover:underline cursor-pointer"
              >
                <KeyRound className="w-3.5 h-3.5" />
                <span>Connect via API Token</span>
              </button>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => handleConnectJira()}
                  className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-[8px] bg-rn-ink text-white hover:bg-rn-ink-variant text-[13px] font-medium cursor-pointer transition-colors"
                >
                  <ExternalLink className="w-4 h-4" />
                  <span>Add Jira site</span>
                </button>
                <button
                  type="button"
                  disabled={testingProvider === 'jira'}
                  onClick={() => handleTestProvider('jira')}
                  className="inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-rn-ink hover:bg-rn-surface-muted text-[13px] font-medium cursor-pointer disabled:opacity-50"
                >
                  <RefreshCw className={`w-4 h-4 ${testingProvider === 'jira' ? 'animate-spin' : ''}`} />
                  <span>Test</span>
                </button>
              </div>
            </div>
          </div>

          {/* GitHub App */}
          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col justify-between gap-4">
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-3">
                  <span className="w-10 h-10 rounded-[8px] bg-rn-surface border border-rn-border flex items-center justify-center shrink-0">
                    <svg className="w-5 h-5" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
                      <path
                        fillRule="evenodd"
                        clipRule="evenodd"
                        d="M12 1.5C6.2 1.5 1.5 6.2 1.5 12C1.5 16.65 4.51 20.58 8.68 21.97C9.21 22.07 9.4 21.74 9.4 21.46C9.4 21.21 9.39 20.38 9.39 19.5C6.75 19.99 6.07 18.86 5.86 18.27C5.74 17.97 5.23 17.04 4.78 16.79C4.41 16.59 3.89 16.1 4.77 16.09C5.6 16.08 6.19 16.85 6.39 17.17C7.34 18.77 8.85 18.32 9.46 18.04C9.55 17.36 9.83 16.9 10.13 16.64C7.79 16.38 5.34 15.47 5.34 11.44C5.34 10.3 5.75 9.35 6.42 8.62C6.31 8.36 5.95 7.28 6.52 5.83C6.52 5.83 7.4 5.55 9.41 6.91C10.25 6.68 11.14 6.56 12.03 6.56C12.92 6.56 13.81 6.68 14.65 6.91C16.66 5.54 17.54 5.83 17.54 5.83C18.11 7.28 17.75 8.36 17.64 8.62C18.31 9.35 18.72 10.29 18.72 11.44C18.72 15.48 16.26 16.38 13.92 16.64C14.3 16.97 14.63 17.6 14.63 18.59C14.63 20 14.62 21.13 14.62 21.46C14.62 21.74 14.81 22.08 15.35 21.97C19.5 20.58 22.5 16.64 22.5 12C22.5 6.2 17.8 1.5 12 1.5Z"
                        fill="#171123"
                      />
                    </svg>
                  </span>
                  <div>
                    <h3 className="text-[15px] font-semibold text-rn-ink">GitHub App</h3>
                    <p className="text-[11px] font-medium text-rn-ink-secondary uppercase tracking-wider">
                      {ghConn?.auth_mode || statusInfo?.app_slug || 'GITHUB_APP_JWT'}
                    </p>
                  </div>
                </div>
                <span
                  className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-[6px] border text-[12px] font-medium shrink-0 ${
                    installations.length > 0 || ghConn?.connected || statusInfo?.configured
                      ? 'bg-rn-success-bg text-rn-success-text border-rn-success-border'
                      : 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border'
                  }`}
                >
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  <span>
                    {installations.length > 0 || ghConn?.connected
                      ? 'Connected'
                      : statusInfo?.configured
                      ? 'Configured'
                      : 'Setup Required'}
                  </span>
                </span>
              </div>

              <div className="p-3 rounded-[8px] bg-rn-surface-muted border border-rn-border space-y-1.5 text-[12px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-rn-ink-variant shrink-0">Instance / Site:</span>
                  <span className="font-sourcecode text-rn-ink truncate">
                    {ghConn?.instance_url || `github.com/apps/${statusInfo?.app_slug || 'ams-code-engineering'}`}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-rn-ink-variant shrink-0">Account / Org:</span>
                  <span className="text-rn-ink truncate">
                    {installations[0]?.account_login || ghConn?.account_email || '—'}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-rn-ink-variant shrink-0">Environment:</span>
                  <span className="text-[11px] font-semibold text-rn-primary uppercase">
                    {ghConn?.environment || 'Cloud'}
                  </span>
                </div>
              </div>
            </div>

            <div className="flex items-center gap-2 pt-1">
              <button
                type="button"
                onClick={handleLaunchGitHubInstall}
                className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-[8px] bg-rn-ink text-white hover:bg-rn-ink-variant text-[13px] font-medium cursor-pointer transition-colors"
              >
                <ExternalLink className="w-4 h-4" />
                <span>{installations.length > 0 ? 'Add GitHub Installation' : 'Install GitHub App'}</span>
              </button>
              <button
                type="button"
                disabled={syncing}
                onClick={handleSyncGitHub}
                className="inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-rn-ink hover:bg-rn-surface-muted text-[13px] font-medium cursor-pointer disabled:opacity-50"
              >
                <RefreshCw className={`w-4 h-4 ${syncing ? 'animate-spin' : ''}`} />
                <span>{syncing ? 'Syncing...' : 'Sync'}</span>
              </button>
            </div>
          </div>
        </div>
      </section>

      {/* Authorized Repositories Table */}
      <div
        id="repositories-table"
        className="bg-rn-surface border border-rn-border rounded-[12px] shadow-sm overflow-hidden"
      >
        <div className="px-4 py-3 border-b border-rn-border flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-[15px] font-semibold text-rn-ink">
              Authorized Repositories ({filteredRepos.length})
            </h2>
            <p className="text-[12px] text-rn-ink-secondary">
              Stable GitHub repository identities and active status governance.
            </p>
          </div>

          <div className="flex items-center gap-2.5 flex-wrap">
            <div className="relative">
              <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-rn-ink-secondary pointer-events-none" />
              <input
                type="search"
                aria-label="Search repositories"
                placeholder="Search repositories..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="pl-9 pr-3 py-1.5 rounded-[8px] bg-rn-surface-muted border border-rn-border text-[13px] text-rn-ink placeholder:text-rn-ink-secondary focus:bg-rn-surface focus:border-rn-primary focus:outline-none w-52"
              />
            </div>

            <div className="inline-flex items-center bg-rn-surface-muted border border-rn-border rounded-[8px] p-0.5 gap-0.5">
              {['all', 'active', 'inactive'].map((f) => (
                <button
                  key={f}
                  type="button"
                  onClick={() => setActiveFilter(f)}
                  className={`px-3 py-1 rounded-[6px] text-[12px] font-medium capitalize transition-colors cursor-pointer ${
                    activeFilter === f
                      ? 'bg-rn-surface text-rn-ink shadow-sm'
                      : 'text-rn-ink-secondary hover:text-rn-ink'
                  }`}
                >
                  {f}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead className="bg-rn-surface-muted border-b border-rn-border">
              <tr>
                <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                  Repository
                </th>
                <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                  GitHub ID
                </th>
                <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                  Visibility
                </th>
                <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                  Default Branch
                </th>
                <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                  Last Synced
                </th>
                <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                  Status
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-rn-border">
              {filteredRepos.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-10 text-center text-[13px] text-rn-ink-secondary">
                    {loading ? 'Loading repositories...' : 'No authorized repositories match the current filter.'}
                  </td>
                </tr>
              ) : (
                filteredRepos.map((r) => (
                  <tr key={r.id} className="hover:bg-rn-surface-muted/60 transition-colors">
                    <td className="px-4 py-3">
                      <p className="text-[13px] font-medium text-rn-ink">
                        {r.repo_name || r.full_name}
                      </p>
                      <p className="text-[12px] text-rn-ink-secondary">
                        Owner: {r.owner || r.account_login || '—'}
                        {r.language ? ` · ${r.language}` : ''}
                      </p>
                    </td>
                    <td className="px-4 py-3">
                      <span className="font-sourcecode text-[12px] text-rn-ink-variant">
                        {r.github_repo_id || r.id}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`px-2.5 py-0.5 rounded-[6px] border text-[12px] font-medium ${
                          r.is_private
                            ? 'bg-rn-surface-muted border-rn-border text-rn-ink-variant'
                            : 'bg-rn-info-bg border-rn-info-border text-rn-info-text'
                        }`}
                      >
                        {r.is_private ? 'Private' : 'Public'}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <span className="font-sourcecode text-[12px] text-rn-ink">
                        {r.default_branch || 'main'}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-[12px] text-rn-ink-secondary tabular-nums">
                      {r.last_synced_at
                        ? new Date(r.last_synced_at).toLocaleString('en-GB', {
                            day: '2-digit',
                            month: 'short',
                            year: 'numeric',
                            hour: '2-digit',
                            minute: '2-digit',
                          })
                        : '—'}
                    </td>
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        onClick={() => handleToggleRepoStatus(r)}
                        title="Click to toggle repository status"
                        className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-[6px] border text-[12px] font-medium cursor-pointer ${
                          r.is_active
                            ? 'bg-rn-success-bg text-rn-success-text border-rn-success-border'
                            : 'bg-rn-surface-muted text-rn-ink-secondary border-rn-border'
                        }`}
                      >
                        {r.is_active ? (
                          <>
                            <CheckCircle2 className="w-3.5 h-3.5" />
                            <span>Active</span>
                          </>
                        ) : (
                          <>
                            <Ban className="w-3.5 h-3.5" />
                            <span>Inactive</span>
                          </>
                        )}
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Jira-to-Repository Mappings */}
      <div className="bg-rn-surface border border-rn-border rounded-[12px] p-5 shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-[15px] font-semibold text-rn-ink">
              Jira Project-to-Repository Mappings
            </h2>
            <p className="text-[12px] text-rn-ink-secondary">
              Configure which repositories Jira tickets are authorized to target.
            </p>
          </div>

          <div className="flex items-center gap-2.5">
            {availableProjects.length > 0 && (
              <select
                aria-label="Select Jira project"
                value={selectedProjectKey}
                onChange={(e) => setSelectedProjectKey(e.target.value)}
                className="px-3 py-1.5 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer"
              >
                {availableProjects.map((p) => {
                  const key = p.key || p.jira_project_key || p.id;
                  return (
                    <option key={key} value={key}>
                      {key} {p.name ? `— ${p.name}` : ''}
                    </option>
                  );
                })}
              </select>
            )}
            <button
              type="button"
              onClick={() => setAddMappingDrawerOpen(true)}
              className="px-3 py-1.5 rounded-[8px] bg-rn-surface border border-rn-border text-rn-ink hover:bg-rn-surface-muted text-[13px] font-medium cursor-pointer"
            >
              Add mapping
            </button>
          </div>
        </div>

        {mappingsLoading ? (
          <div className="p-8 text-center text-[13px] text-rn-ink-secondary">
            Loading project mappings...
          </div>
        ) : projectMappings.length === 0 ? (
          <div className="p-10 rounded-[10px] bg-rn-surface-muted border border-dashed border-rn-border flex flex-col items-center justify-center text-center gap-2">
            <Layers className="w-7 h-7 text-rn-ink-secondary/50" />
            <p className="text-[14px] font-semibold text-rn-ink">
              No repositories mapped to a Jira project yet
            </p>
            <p className="text-[13px] text-rn-ink-secondary max-w-md">
              Map an authorized repository so AI agents can resolve code-level tickets under that Jira project.
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto border border-rn-border rounded-[10px]">
            <table className="w-full text-left border-collapse">
              <thead className="bg-rn-surface-muted border-b border-rn-border">
                <tr>
                  <th className="px-4 py-2 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Repository
                  </th>
                  <th className="px-4 py-2 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Branch Rule
                  </th>
                  <th className="px-4 py-2 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Role
                  </th>
                  <th className="px-4 py-2 text-[11px] font-semibold text-rn-ink-variant uppercase text-right">
                    Remove
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-rn-border">
                {projectMappings.map((m) => (
                  <tr key={m.repository_id || m.id} className="hover:bg-rn-surface-muted/50">
                    <td className="px-4 py-2.5 text-[13px] font-medium text-rn-ink">
                      {m.repo_name || m.repository_name || m.repository_id}
                    </td>
                    <td className="px-4 py-2.5">
                      <span className="font-sourcecode text-[12px] text-rn-ink-secondary">
                        {m.branch_mapping_rule || 'agentic/{ticket_id}'}
                      </span>
                    </td>
                    <td className="px-4 py-2.5">
                      <span className="px-2 py-0.5 rounded-[6px] bg-rn-primary-container text-rn-primary border border-rn-primary-border text-[11px] font-medium">
                        {m.is_primary ? 'Primary' : `Priority ${m.priority || 1}`}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      <button
                        type="button"
                        onClick={() => handleRemoveMapping(m.repository_id)}
                        className="p-1.5 rounded-[6px] text-rn-ink-secondary hover:text-rn-danger-text hover:bg-rn-danger-bg cursor-pointer"
                        aria-label="Remove mapping"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Add Mapping 480px Drawer */}
      {addMappingDrawerOpen && (
        <div
          className="fixed inset-0 z-40 flex justify-end bg-rn-ink/30"
          onClick={() => setAddMappingDrawerOpen(false)}
        >
          <aside
            aria-label="Add Jira to repository mapping"
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-[480px] bg-rn-surface border-l border-rn-border h-full flex flex-col justify-between shadow-lg"
          >
            <div className="p-5 border-b border-rn-border flex items-center justify-between">
              <h2 className="text-[15px] font-semibold text-rn-ink">
                Add Jira-to-Repository Mapping
              </h2>
              <button
                type="button"
                onClick={() => setAddMappingDrawerOpen(false)}
                aria-label="Close drawer"
                className="w-8 h-8 rounded-[6px] border border-rn-border bg-rn-surface hover:bg-rn-surface-muted flex items-center justify-center cursor-pointer"
              >
                <X className="w-4 h-4 text-rn-ink" />
              </button>
            </div>

            <form
              id="add-mapping-form"
              onSubmit={handleCreateMapping}
              className="flex-1 p-5 space-y-4"
            >
              <div>
                <label htmlFor="map-jira" className="block text-[13px] font-medium text-rn-ink mb-1">
                  Jira Project
                </label>
                <select
                  id="map-jira"
                  value={selectedProjectKey}
                  onChange={(e) => setSelectedProjectKey(e.target.value)}
                  className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink"
                >
                  {availableProjects.map((p) => {
                    const key = p.key || p.jira_project_key || p.id;
                    return (
                      <option key={key} value={key}>
                        {key} {p.name ? `— ${p.name}` : ''}
                      </option>
                    );
                  })}
                </select>
              </div>

              <div>
                <label htmlFor="map-repo" className="block text-[13px] font-medium text-rn-ink mb-1">
                  Authorized Repository
                </label>
                <select
                  id="map-repo"
                  required
                  value={newMappingRepoId}
                  onChange={(e) => setNewMappingRepoId(e.target.value)}
                  className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink"
                >
                  <option value="">Select repository...</option>
                  {repositories
                    .filter((r) => r.is_active)
                    .map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.repo_name || r.full_name}
                      </option>
                    ))}
                </select>
              </div>

              <div>
                <label htmlFor="map-branch" className="block text-[13px] font-medium text-rn-ink mb-1">
                  Branch Naming Rule
                </label>
                <input
                  id="map-branch"
                  type="text"
                  value={newMappingBranchRule}
                  onChange={(e) => setNewMappingBranchRule(e.target.value)}
                  className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border font-sourcecode text-[12px] text-rn-ink"
                />
              </div>
            </form>

            <div className="p-4 border-t border-rn-border flex justify-end gap-2.5">
              <button
                type="button"
                onClick={() => setAddMappingDrawerOpen(false)}
                className="px-4 py-2 rounded-[8px] border border-rn-border bg-rn-surface text-rn-ink hover:bg-rn-surface-muted text-[13px] font-medium cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                form="add-mapping-form"
                className="px-4 py-2 rounded-[8px] bg-rn-primary hover:bg-rn-primary-hover text-white text-[13px] font-medium cursor-pointer"
              >
                Save mapping
              </button>
            </div>
          </aside>
        </div>
      )}

      {/* Jira API Token Modal */}
      {jiraTokenModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-rn-ink/40 p-4"
          onClick={() => setJiraTokenModalOpen(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md bg-rn-surface border border-rn-border rounded-[12px] p-5 shadow-lg space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-[15px] font-semibold text-rn-ink">Connect Jira via API Token</h3>
              <button
                type="button"
                onClick={() => setJiraTokenModalOpen(false)}
                className="p-1 rounded-[6px] hover:bg-rn-surface-muted cursor-pointer"
              >
                <X className="w-4 h-4 text-rn-ink" />
              </button>
            </div>
            <form onSubmit={handleSaveJiraToken} className="space-y-3">
              <div>
                <label className="block text-[12px] font-medium text-rn-ink mb-1">Jira Site URL</label>
                <input
                  type="url"
                  required
                  placeholder="https://your-org.atlassian.net"
                  value={jiraTokenForm.site_url}
                  onChange={(e) => setJiraTokenForm({ ...jiraTokenForm, site_url: e.target.value })}
                  className="w-full px-3 py-2 rounded-[8px] border border-rn-border text-[13px] text-rn-ink"
                />
              </div>
              <div>
                <label className="block text-[12px] font-medium text-rn-ink mb-1">Atlassian Email</label>
                <input
                  type="email"
                  required
                  placeholder="you@company.com"
                  value={jiraTokenForm.email}
                  onChange={(e) => setJiraTokenForm({ ...jiraTokenForm, email: e.target.value })}
                  className="w-full px-3 py-2 rounded-[8px] border border-rn-border text-[13px] text-rn-ink"
                />
              </div>
              <div>
                <label className="block text-[12px] font-medium text-rn-ink mb-1">API Token</label>
                <input
                  type="password"
                  required
                  placeholder="Atlassian API token"
                  value={jiraTokenForm.api_token}
                  onChange={(e) => setJiraTokenForm({ ...jiraTokenForm, api_token: e.target.value })}
                  className="w-full px-3 py-2 rounded-[8px] border border-rn-border text-[13px] text-rn-ink"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setJiraTokenModalOpen(false)}
                  className="px-4 py-2 rounded-[8px] border border-rn-border text-[13px] font-medium text-rn-ink cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingJiraToken}
                  className="px-4 py-2 rounded-[8px] bg-rn-primary text-white text-[13px] font-medium cursor-pointer disabled:opacity-50"
                >
                  {savingJiraToken ? 'Connecting...' : 'Save & Connect'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {githubSelection && (
        <GitHubLinkDialog
          selection={githubSelection}
          onClose={() => setGithubSelection(null)}
          onSaved={() => {
            setGithubSelection(null);
            loadAllData();
          }}
        />
      )}

      {jiraSelection && (
        <JiraSitePicker
          selection={jiraSelection}
          onClose={() => setJiraSelection(null)}
          onSaved={() => {
            setJiraSelection(null);
            loadAllData();
          }}
        />
      )}

      {confirmation && (
        <ConfirmDialog
          title={confirmation.title}
          message={confirmation.message}
          confirmLabel={confirmation.confirmLabel}
          onConfirm={confirmation.onConfirm}
          onClose={() => setConfirmation(null)}
        />
      )}
    </div>
  );
}
