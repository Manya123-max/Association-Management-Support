import React, { useState, useEffect, useCallback } from 'react';
import {
  GitBranch,
  RefreshCw,
  Search,
  Filter,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  ExternalLink,
  ShieldCheck,
  Plus,
  Trash2,
  Settings2,
  Layers,
  ArrowRight,
  Lock,
  Globe,
  Radio,
  Sliders,
  AlertCircle,
  Check,
  Code,
  Copy
} from 'lucide-react';
import { apiService } from '../services/apiService';
import { GitHubAppStatusCard } from '../components/github/GitHubAppStatusCard';
import { ConnectedInstallationsCard } from '../components/github/ConnectedInstallationsCard';
import { RepositoryRegistrySection } from '../components/github/RepositoryRegistrySection';
import { GitHubLinkDialog } from '../components/github/GitHubLinkDialog';
import { ProjectMappingsSection } from '../components/github/ProjectMappingsSection';

function GitHubIcon(props) {
  return (
    <svg viewBox="0 0 24 24" width="24" height="24" stroke="currentColor" strokeWidth="2" fill="none" strokeLinecap="round" strokeLinejoin="round" {...props}>
      <path d="M9 19c-5 1.5-5-2.5-7-3m14 6v-3.87a3.37 3.37 0 0 0-.94-2.61c3.14-.35 6.44-1.54 6.44-7A5.44 5.44 0 0 0 20 4.77 5.07 5.07 0 0 0 19.91 1S18.73.65 16 2.48a13.38 13.38 0 0 0-7 0C6.27.65 5.09 1 5.09 1A5.07 5.07 0 0 0 5 4.77a5.44 5.44 0 0 0-1.5 3.78c0 5.42 3.3 6.61 6.44 7A3.37 3.37 0 0 0 9 18.13V22"></path>
    </svg>
  );
}

export function GitHubIntegrationPage() {
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [statusInfo, setStatusInfo] = useState(null);
  const [installations, setInstallations] = useState([]);
  const [repositories, setRepositories] = useState([]);
  const [selectedInstallation, setSelectedInstallation] = useState(null);

  // Search & Filter state
  const [searchQuery, setSearchQuery] = useState('');
  const [activeFilter, setActiveFilter] = useState('all'); // 'all', 'active', 'inactive'

  // Jira Project Mapping state
  const [selectedProjectKey, setSelectedProjectKey] = useState('');
  const [availableProjects, setAvailableProjects] = useState([]);
  const [projectMappings, setProjectMappings] = useState([]);
  const [mappingsLoading, setMappingsLoading] = useState(false);

  // Modal & Notification state
  const [disconnectModalOpen, setDisconnectModalOpen] = useState(false);
  const [targetDisconnectInst, setTargetDisconnectInst] = useState(null);
  const [addMappingModalOpen, setAddMappingModalOpen] = useState(false);
  const [connectModalOpen, setConnectModalOpen] = useState(false);
  const [availableInstallations, setAvailableInstallations] = useState([]);
  const [githubSelection, setGithubSelection] = useState(null);
  const [loadingAvailable, setLoadingAvailable] = useState(false);
  const [connectingInstId, setConnectingInstId] = useState(null);
  const [showManualForm, setShowManualForm] = useState(false);
  const [manualInstId, setManualInstId] = useState('');
  const [manualAccountLogin, setManualAccountLogin] = useState('');
  const [connecting, setConnecting] = useState(false);
  const [notification, setNotification] = useState(null);
  const [installingPopupActive, setInstallingPopupActive] = useState(false);
  const popupRef = React.useRef(null);
  const pollIntervalRef = React.useRef(null);

  // Mapping Form State
  const [newMappingRepoId, setNewMappingRepoId] = useState('');
  const [newMappingPriority, setNewMappingPriority] = useState(1);
  const [newMappingIsPrimary, setNewMappingIsPrimary] = useState(true);
  const [newMappingBranchRule, setNewMappingBranchRule] = useState('agentic/{ticket_id}_{plan_hash}');
  const [newMappingAutoPR, setNewMappingAutoPR] = useState(true);
  const [newMappingAllowMulti, setNewMappingAllowMulti] = useState(false);

  const showNotification = (type, message) => {
    setNotification({ type, message });
    setTimeout(() => setNotification(null), 5000);
  };

  const loadAllData = useCallback(async () => {
    setLoading(true);
    try {
      const [statusRes, instRes, repoRes, projRes] = await Promise.all([
        apiService.getGitHubIntegrationStatus().catch(() => null),
        apiService.getGitHubInstallations().catch(() => ({ installations: [] })),
        apiService.getTenantRepositories().catch(() => ({ repositories: [] })),
        apiService.getProjects().catch(() => [])
      ]);

      setStatusInfo(statusRes);
      setInstallations(instRes?.installations || []);
      setRepositories(repoRes?.repositories || []);
      if (projRes && Array.isArray(projRes) && projRes.length > 0) {
        setAvailableProjects(projRes);
        const firstKey = projRes[0].key || projRes[0].jira_project_key || projRes[0].id || '';
        if (firstKey) {
          setSelectedProjectKey((prev) => prev || firstKey);
        }
      }

      if (instRes?.installations?.length > 0) {
        setSelectedInstallation(instRes.installations[0]);
      }
    } catch (err) {
      showNotification('error', `Failed to load GitHub integration data: ${err.message}`);
    } finally {
      setLoading(false);
    }
  }, []);

  const loadAvailableInstallations = useCallback(async () => {
    setLoadingAvailable(true);
    try {
      const res = await apiService.getAvailableGitHubInstallations();
      setAvailableInstallations(res?.installations || []);
    } catch (err) {
      console.error('Failed to load available installations:', err);
      setAvailableInstallations([]);
    } finally {
      setLoadingAvailable(false);
    }
  }, []);

  const handleOpenConnectModal = () => {
    if (!statusInfo?.may_link_by_number) {
      handleLaunchGitHubInstall();
      return;
    }
    setConnectModalOpen(true);
    setShowManualForm(false);
    loadAvailableInstallations();
  };

  const handle1ClickConnect = async (instId, login) => {
    setConnectingInstId(instId);
    try {
      showNotification('info', `Connecting ${login || 'installation'} and synchronizing repositories...`);
      const res = await apiService.completeGitHubInstallationCallback(instId, 'install', 'tenant_default');
      showNotification('success', res.message || `Connected ${login} successfully!`);
      setConnectModalOpen(false);
      await loadAllData();
      if (selectedProjectKey) await loadProjectMappings(selectedProjectKey);
      setTimeout(() => {
        document.getElementById('repositories-table')?.scrollIntoView({ behavior: 'smooth' });
      }, 300);
    } catch (err) {
      showNotification('error', `Connection failed: ${err.message}`);
    } finally {
      setConnectingInstId(null);
    }
  };

  const handleViewRepositories = (accountLogin = null) => {
    if (accountLogin) {
      setSearchQuery(accountLogin);
    }
    setConnectModalOpen(false);
    setTimeout(() => {
      document.getElementById('repositories-table')?.scrollIntoView({ behavior: 'smooth' });
    }, 150);
  };

  const loadProjectMappings = useCallback(async (projectKey) => {
    if (!projectKey) return;
    setMappingsLoading(true);
    try {
      const res = await apiService.getProjectRepositoryMappings(projectKey.trim().toUpperCase());
      setProjectMappings(res?.mappings || []);
    } catch (err) {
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

  const startGitHubLink = useCallback(async () => {
    try {
      window.location.href = (await apiService.startGitHubLink()).authorize_url;
    } catch (err) {
      showNotification('error', err.message || 'GitHub sign-in could not be started.');
    }
  }, []);

  // Back from GitHub sign-in: either a list to choose from or a reason it failed
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('github_error')) showNotification('error', params.get('github_error'));
    if (params.get('github_select')) setGithubSelection(params.get('github_select'));
    if (params.get('github_error') || params.get('github_select')) {
      window.history.replaceState({}, document.title, window.location.pathname);
    }
  }, []);

  const closeGithubSelection = useCallback(() => setGithubSelection(null), []);

  // Catch 1-click GitHub installation redirect params (installation_id, setup_action, state)
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const installationId = params.get('installation_id');
    const setupAction = params.get('setup_action') || 'install';
    const stateParam = params.get('state');

    if (installationId) {
      const idNum = parseInt(installationId, 10);

      // If running inside a popup window, signal parent opener window and close popup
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
          // The number in the address proves nothing, so GitHub is asked who owns it.
          await startGitHubLink();
          return;
        }
        showNotification('info', `Connecting GitHub installation #${idNum} and synchronizing repositories...`);
        try {
          const res = await apiService.completeGitHubInstallationCallback(idNum, setupAction, stateParam);
          showNotification('success', res.message || 'GitHub App connected and repositories synchronized successfully!');
          window.history.replaceState({}, document.title, window.location.pathname);
          await loadAllData();
          if (selectedProjectKey) await loadProjectMappings(selectedProjectKey);
          setTimeout(() => {
            document.getElementById('repositories-table')?.scrollIntoView({ behavior: 'smooth' });
          }, 300);
        } catch (err) {
          showNotification('error', `Failed to connect installation from redirect: ${err.message}`);
        }
      };
      runCallback();
    }
  }, [loadAllData, selectedProjectKey, loadProjectMappings, startGitHubLink]);

  // Listen for messages from child popup window
  useEffect(() => {
    const handleMessage = async (event) => {
      if (event.data?.type === 'GITHUB_INSTALL_SUCCESS') {
        const idNum = event.data.installationId;
        if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
        setInstallingPopupActive(false);
        if (popupRef.current && !popupRef.current.closed) {
          try { popupRef.current.close(); } catch (_) {}
        }
        showNotification('info', `GitHub installation #${idNum} completed. Synchronizing repositories...`);
        try {
          const res = await apiService.completeGitHubInstallationCallback(idNum, 'install', 'tenant_default');
          showNotification('success', res.message || 'GitHub App connected and repositories synchronized successfully!');
          await loadAllData();
          if (selectedProjectKey) await loadProjectMappings(selectedProjectKey);
          setTimeout(() => {
            document.getElementById('repositories-table')?.scrollIntoView({ behavior: 'smooth' });
          }, 300);
        } catch (err) {
          showNotification('error', `Failed to sync installation: ${err.message}`);
        }
      }
    };
    window.addEventListener('message', handleMessage);
    return () => window.removeEventListener('message', handleMessage);
  }, [loadAllData, selectedProjectKey, loadProjectMappings]);

  // Open GitHub installation in a dedicated popup window and auto-detect completion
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

    // Center coordinates for popup
    const width = 850;
    const height = 850;
    const left = Math.max(0, Math.floor(window.screen.width / 2 - width / 2));
    const top = Math.max(0, Math.floor(window.screen.height / 2 - height / 2));

    const popup = window.open(
      installUrl,
      'GitHubAppInstallWindow',
      `width=${width},height=${height},top=${top},left=${left},scrollbars=yes,status=no`
    );

    if (!popup || popup.closed || typeof popup.closed === 'undefined') {
      // If browser blocked popup, fallback to same-tab navigation
      window.location.href = installUrl;
      return;
    }

    popupRef.current = popup;
    setInstallingPopupActive(true);

    const initialTimestamp = Date.now();
    const existingIds = new Set(installations.map(i => i.installation_id));
    const initialUpdatedMap = new Map();
    installations.forEach(i => {
      if (i.updated_at) initialUpdatedMap.set(i.installation_id, new Date(i.updated_at).getTime());
    });

    if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);

    let pollAttempts = 0;
    pollIntervalRef.current = setInterval(async () => {
      pollAttempts += 1;

      // Stop polling after 4 minutes if user abandoned
      if (pollAttempts > 160) {
        clearInterval(pollIntervalRef.current);
        setInstallingPopupActive(false);
        return;
      }

      try {
        const available = await apiService.getAvailableGitHubInstallations();
        const detected = available?.installations || [];

        // Check if an installation was newly created, not yet connected, or updated while popup open
        const matched = detected.find(i => {
          if (!existingIds.has(i.installation_id)) return true;
          if (!i.is_connected) return true;
          if (i.updated_at) {
            const upTime = new Date(i.updated_at).getTime();
            const prevTime = initialUpdatedMap.get(i.installation_id) || 0;
            if (upTime > prevTime && upTime >= initialTimestamp - 5000) return true;
          }
          return false;
        });

        if (matched) {
          clearInterval(pollIntervalRef.current);
          setInstallingPopupActive(false);

          // Close the popup window automatically!
          if (popupRef.current && !popupRef.current.closed) {
            try {
              popupRef.current.close();
            } catch (_) {}
          }

          showNotification('info', `Detected GitHub installation for ${matched.account_login}. Synchronizing repositories...`);
          const res = await apiService.completeGitHubInstallationCallback(
            matched.installation_id,
            'install',
            'tenant_default'
          );
          showNotification('success', res.message || `Connected ${matched.account_login} and synchronized repositories!`);
          await loadAllData();
          if (selectedProjectKey) await loadProjectMappings(selectedProjectKey);
          setTimeout(() => {
            document.getElementById('repositories-table')?.scrollIntoView({ behavior: 'smooth' });
          }, 300);
          return;
        }

        // If user manually closed popup
        if (popup.closed) {
          clearInterval(pollIntervalRef.current);
          setInstallingPopupActive(false);
          loadAllData();
        }
      } catch (err) {
        console.error('Polling error:', err);
      }
    }, 1500);
  };

  useEffect(() => {
    return () => {
      if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
    };
  }, []);

  // Auto-detect newly added GitHub installations if user configured on GitHub and focused back
  useEffect(() => {
    // With other companies on the server, a new installation may be theirs.
    if (!statusInfo?.may_link_by_number) return undefined;
    const handleFocusCheck = async () => {
      try {
        const available = await apiService.getAvailableGitHubInstallations();
        const unlinked = (available?.installations || []).filter(i => !i.is_connected);
        if (unlinked.length > 0) {
          const target = unlinked[0];
          showNotification('info', `Detected new GitHub installation for ${target.account_login}. Synchronizing...`);
          const res = await apiService.completeGitHubInstallationCallback(target.installation_id, 'install', 'tenant_default');
          showNotification('success', res.message || `Connected ${target.account_login} and synchronized repositories!`);
          await loadAllData();
          if (selectedProjectKey) await loadProjectMappings(selectedProjectKey);
          setTimeout(() => {
            document.getElementById('repositories-table')?.scrollIntoView({ behavior: 'smooth' });
          }, 300);
        }
      } catch (_) {}
    };

    window.addEventListener('focus', handleFocusCheck);
    const handleVisibility = () => {
      if (document.visibilityState === 'visible') {
        handleFocusCheck();
      }
    };
    document.addEventListener('visibilitychange', handleVisibility);

    return () => {
      window.removeEventListener('focus', handleFocusCheck);
      document.removeEventListener('visibilitychange', handleVisibility);
    };
  }, [loadAllData, selectedProjectKey, loadProjectMappings, statusInfo?.may_link_by_number]);

  // Synchronize repositories
  const handleSyncInstallation = async (instId) => {
    setSyncing(true);
    try {
      const res = await apiService.syncGitHubInstallation(instId);
      showNotification('success', res.message || 'Repositories synchronized successfully.');
      await loadAllData();
      if (selectedProjectKey) await loadProjectMappings(selectedProjectKey);
    } catch (err) {
      showNotification('error', `Sync failed: ${err.message}`);
    } finally {
      setSyncing(false);
    }
  };

  // Connect existing GitHub Installation manually (e.g. for local dev when webhooks aren't public)
  const handleConnectInstallation = async (e) => {
    e.preventDefault();
    if (!manualInstId || !manualAccountLogin) return;
    setConnecting(true);
    try {
      await apiService.registerInstallation({
        installation_id: parseInt(manualInstId.trim(), 10),
        account_login: manualAccountLogin.trim(),
        account_type: 'User',
        app_slug: statusInfo?.app_slug || 'ams-code-engineering'
      });
      showNotification('success', `Installation ${manualAccountLogin} registered. Synchronizing repositories...`);
      setConnectModalOpen(false);
      const instNum = parseInt(manualInstId.trim(), 10);
      setManualInstId('');
      setManualAccountLogin('');
      await handleSyncInstallation(instNum);
    } catch (err) {
      showNotification('error', `Failed to register installation: ${err.message}`);
    } finally {
      setConnecting(false);
    }
  };

  // Toggle repository active status
  const handleToggleRepoStatus = async (repo) => {
    try {
      const nextStatus = !repo.is_active;
      await apiService.updateRepositoryStatus(repo.id, nextStatus);
      showNotification('success', `Repository ${repo.repo_name} set to ${nextStatus ? 'Active' : 'Inactive'}.`);
      setRepositories(prev => prev.map(r => r.id === repo.id ? { ...r, is_active: nextStatus } : r));
      if (selectedProjectKey) await loadProjectMappings(selectedProjectKey);
    } catch (err) {
      showNotification('error', `Failed to update status: ${err.message}`);
    }
  };

  // Disconnect installation
  const handleConfirmDisconnect = async () => {
    if (!targetDisconnectInst) return;
    try {
      await apiService.disconnectGitHubInstallation(targetDisconnectInst.installation_id);
      showNotification('success', `Installation ${targetDisconnectInst.account_login} disconnected successfully.`);
      setDisconnectModalOpen(false);
      setTargetDisconnectInst(null);
      await loadAllData();
      if (selectedProjectKey) await loadProjectMappings(selectedProjectKey);
    } catch (err) {
      showNotification('error', `Disconnect failed: ${err.message}`);
    }
  };

  // Create Project Mapping
  const handleCreateMapping = async (e) => {
    e.preventDefault();
    if (!newMappingRepoId || !selectedProjectKey) return;
    try {
      await apiService.createProjectRepositoryMapping(selectedProjectKey.trim().toUpperCase(), {
        repository_id: newMappingRepoId,
        is_primary: newMappingIsPrimary,
        priority: parseInt(newMappingPriority, 10) || 1,
        branch_mapping_rule: newMappingBranchRule || 'feature/{ticket_id}',
        auto_pr_enabled: newMappingAutoPR,
        allow_multi_project_mapping: newMappingAllowMulti
      });
      showNotification('success', `Mapped repository to project ${selectedProjectKey.toUpperCase()}`);
      setAddMappingModalOpen(false);
      setNewMappingRepoId('');
      setNewMappingIsPrimary(false);
      setNewMappingPriority(1);
      setNewMappingAllowMulti(false);
      await loadProjectMappings(selectedProjectKey);
    } catch (err) {
      showNotification('error', `Mapping failed: ${err.message}`);
    }
  };

  // Delete Project Mapping
  const handleRemoveMapping = async (repoId) => {
    if (!confirm('Are you sure you want to remove this project repository mapping?')) return;
    try {
      await apiService.removeProjectRepositoryMapping(selectedProjectKey.trim().toUpperCase(), repoId);
      showNotification('success', 'Mapping removed successfully.');
      await loadProjectMappings(selectedProjectKey);
    } catch (err) {
      showNotification('error', `Failed to remove mapping: ${err.message}`);
    }
  };

  // Filtered repositories
  const filteredRepositories = repositories.filter(repo => {
    const matchesSearch = !searchQuery || 
      repo.full_name?.toLowerCase().includes(searchQuery.toLowerCase()) ||
      repo.repo_name?.toLowerCase().includes(searchQuery.toLowerCase()) ||
      repo.owner?.toLowerCase().includes(searchQuery.toLowerCase()) ||
      repo.primary_language?.toLowerCase().includes(searchQuery.toLowerCase());

    const matchesActive = activeFilter === 'all' || 
      (activeFilter === 'active' && repo.is_active) ||
      (activeFilter === 'inactive' && !repo.is_active);

    return matchesSearch && matchesActive;
  });

  return (
    <div className="min-h-screen bg-slate-50/60 p-6 space-y-6">
      {/* Toast Notification */}
      {notification && (
        <div className={`fixed top-4 right-4 z-50 flex items-center gap-3 px-4 py-3 rounded-xl shadow-lg border text-sm font-medium animate-in fade-in slide-in-from-top-2 ${
          notification.type === 'success' 
            ? 'bg-emerald-50 text-emerald-800 border-emerald-200' 
            : 'bg-rose-50 text-rose-800 border-rose-200'
        }`}>
          {notification.type === 'success' ? <CheckCircle2 className="w-5 h-5 text-emerald-600" /> : <AlertTriangle className="w-5 h-5 text-rose-600" />}
          <span>{notification.message}</span>
        </div>
      )}

      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-2 border-b border-slate-200">
        <div>
          <div className="flex items-center gap-2.5">
            <div className="p-2 bg-purple-100 text-purple-700 rounded-lg">
              <GitHubIcon className="w-5 h-5" />
            </div>
            <h1 className="text-xl font-bold text-slate-900">GitHub App & Repository Integrations</h1>
          </div>
          <p className="text-xs text-slate-500 mt-1">
            Manage multi-tenant connected GitHub installations, authorized repositories, and Jira project mappings.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            onClick={loadAllData}
            disabled={loading}
            className="flex items-center gap-1.5 px-3 py-2 text-xs font-semibold text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 shadow-xs transition"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>

          {statusInfo?.app_slug && (
            <button
              onClick={handleLaunchGitHubInstall}
              className="flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold text-white bg-purple-600 rounded-lg hover:bg-purple-700 shadow-xs transition"
              title={statusInfo.user_auth_ready ? 'Sign in to GitHub to choose an account you own' : 'Install or configure the GitHub App'}
            >
              <ExternalLink className="w-3.5 h-3.5" />
              {statusInfo.user_auth_ready ? 'Connect GitHub' : 'Install GitHub App'}
            </button>
          )}
        </div>
      </div>

      {/* Grid: Installation Status & Overview */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <GitHubAppStatusCard
          statusInfo={statusInfo}
          onCopySetupUrl={(url) => {
            navigator.clipboard.writeText(url);
            showNotification('success', 'Setup URL copied to clipboard!');
          }}
        />
        <ConnectedInstallationsCard
          installations={installations}
          syncing={syncing}
          GitHubIcon={GitHubIcon}
          onOpenConnectModal={handleOpenConnectModal}
          onViewRepositories={handleViewRepositories}
          onSyncInstallation={handleSyncInstallation}
          onRequestDisconnect={(inst) => {
            setTargetDisconnectInst(inst);
            setDisconnectModalOpen(true);
          }}
        />
      </div>

      <RepositoryRegistrySection
        filteredRepositories={filteredRepositories}
        searchQuery={searchQuery}
        onSearchChange={setSearchQuery}
        activeFilter={activeFilter}
        onFilterChange={setActiveFilter}
        onToggleRepoStatus={handleToggleRepoStatus}
      />

      <ProjectMappingsSection
        selectedProjectKey={selectedProjectKey}
        onSelectProjectKey={setSelectedProjectKey}
        availableProjects={availableProjects}
        mappingsLoading={mappingsLoading}
        projectMappings={projectMappings}
        onOpenAddMapping={() => setAddMappingModalOpen(true)}
        onRemoveMapping={handleRemoveMapping}
      />

      {githubSelection && (
        <GitHubLinkDialog
          selection={githubSelection}
          onClose={closeGithubSelection}
          onLinked={(message) => {
            setGithubSelection(null);
            showNotification('success', message);
            loadAllData();
          }}
        />
      )}

      {/* Modal: Add Project Repository Mapping */}
      {addMappingModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 backdrop-blur-xs p-4 animate-in fade-in">
          <div className="bg-white rounded-2xl shadow-xl border border-slate-200 max-w-md w-full p-6 space-y-4">
            <div className="flex items-center justify-between pb-2 border-b border-slate-100">
              <h3 className="text-base font-bold text-slate-900 flex items-center gap-2">
                <Plus className="w-4 h-4 text-purple-600" />
                Map Repository to {selectedProjectKey}
              </h3>
              <button
                onClick={() => setAddMappingModalOpen(false)}
                className="text-slate-400 hover:text-slate-600 text-sm font-bold"
              >
                ✕
              </button>
            </div>

            <form onSubmit={handleCreateMapping} className="space-y-3.5 text-xs">
              <div>
                <label className="font-semibold text-slate-700 block mb-1">Target Jira Project *</label>
                <select
                  value={selectedProjectKey}
                  onChange={(e) => setSelectedProjectKey(e.target.value.toUpperCase())}
                  className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-purple-500 font-mono font-bold text-slate-800"
                >
                  {availableProjects && availableProjects.length > 0 ? (
                    availableProjects.map((p) => {
                      const key = p.key || p.jira_project_key || p.id;
                      const name = p.name || key;
                      return (
                        <option key={key} value={key}>
                          {key} ({name})
                        </option>
                      );
                    })
                  ) : (
                    <option value="">No Jira projects found</option>
                  )}
                </select>
              </div>

              <div>
                <label className="font-semibold text-slate-700 block mb-1">Select Repository *</label>
                <select
                  required
                  value={newMappingRepoId}
                  onChange={(e) => setNewMappingRepoId(e.target.value)}
                  className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-purple-500"
                >
                  <option value="">-- Choose an authorized repository --</option>
                  {repositories.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.full_name} ({r.visibility}) {!r.is_active ? '[Inactive]' : ''}
                    </option>
                  ))}
                </select>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="font-semibold text-slate-700 block mb-1">Priority Rank</label>
                  <input
                    type="number"
                    min="1"
                    max="100"
                    value={newMappingPriority}
                    onChange={(e) => setNewMappingPriority(e.target.value)}
                    className="w-full px-3 py-1.5 bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-purple-500"
                  />
                </div>

                <div>
                  <label className="font-semibold text-slate-700 block mb-1">Branch Rule</label>
                  <input
                    type="text"
                    value={newMappingBranchRule}
                    onChange={(e) => setNewMappingBranchRule(e.target.value)}
                    className="w-full px-3 py-1.5 bg-slate-50 border border-slate-200 rounded-lg font-mono focus:outline-none focus:ring-1 focus:ring-purple-500"
                  />
                </div>
              </div>

              <div className="space-y-2 pt-2 border-t border-slate-100">
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={newMappingIsPrimary}
                    onChange={(e) => setNewMappingIsPrimary(e.target.checked)}
                    className="rounded text-purple-600 focus:ring-purple-500"
                  />
                  <span className="font-semibold text-slate-700">Set as Primary Codebase</span>
                </label>

                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={newMappingAutoPR}
                    onChange={(e) => setNewMappingAutoPR(e.target.checked)}
                    className="rounded text-purple-600 focus:ring-purple-500"
                  />
                  <span className="font-semibold text-slate-700">Enable Autonomous Pull Requests</span>
                </label>

                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={newMappingAllowMulti}
                    onChange={(e) => setNewMappingAllowMulti(e.target.checked)}
                    className="rounded text-purple-600 focus:ring-purple-500"
                  />
                  <div>
                    <span className="font-semibold text-slate-700">Allow Multi-Project Mapping</span>
                    <span className="text-[10px] text-slate-400 block">
                      Explicit authorization required if this repository is mapped to other Jira projects.
                    </span>
                  </div>
                </label>
              </div>

              <div className="flex items-center justify-end gap-2 pt-4 border-t border-slate-100">
                <button
                  type="button"
                  onClick={() => setAddMappingModalOpen(false)}
                  className="px-3.5 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 rounded-lg transition"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={!newMappingRepoId}
                  className="px-4 py-1.5 text-xs font-semibold text-white bg-purple-600 hover:bg-purple-700 disabled:opacity-50 rounded-lg shadow-xs transition"
                >
                  Confirm Mapping
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal: Confirm Disconnect */}
      {disconnectModalOpen && targetDisconnectInst && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 backdrop-blur-xs p-4 animate-in fade-in">
          <div className="bg-white rounded-2xl shadow-xl border border-slate-200 max-w-sm w-full p-6 space-y-4">
            <div className="flex items-center gap-3 text-rose-600">
              <AlertTriangle className="w-6 h-6 shrink-0" />
              <h3 className="text-base font-bold text-slate-900">Disconnect GitHub App?</h3>
            </div>

            <p className="text-xs text-slate-600 leading-relaxed">
              Are you sure you want to disconnect installation{' '}
              <strong className="text-slate-900">{targetDisconnectInst.account_login}</strong>?
              This will deactivate access to all associated repositories and purge cached access tokens.
            </p>

            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => {
                  setDisconnectModalOpen(false);
                  setTargetDisconnectInst(null);
                }}
                className="px-3.5 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 rounded-lg transition"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmDisconnect}
                className="px-4 py-1.5 text-xs font-semibold text-white bg-rose-600 hover:bg-rose-700 rounded-lg shadow-xs transition"
              >
                Disconnect
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal: Connect GitHub Installation (1-Click or Discovered) */}
      {connectModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 backdrop-blur-xs p-4 animate-in fade-in">
          <div className="bg-white rounded-2xl shadow-xl border border-slate-200 max-w-lg w-full p-6 space-y-4 max-h-[90vh] overflow-y-auto">
            <div className="flex items-center justify-between pb-3 border-b border-slate-100">
              <div>
                <h3 className="text-base font-bold text-slate-900 flex items-center gap-2">
                  <Radio className="w-4 h-4 text-purple-600" />
                  Connect Installed GitHub App
                </h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  Connect your GitHub accounts and synchronize authorized repositories in 1 click.
                </p>
              </div>
              <button
                onClick={() => setConnectModalOpen(false)}
                className="text-slate-400 hover:text-slate-600 text-sm font-bold p-1"
              >
                ✕
              </button>
            </div>

            {/* Discovered GitHub Installations */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold text-slate-700">
                  Detected GitHub Installations
                </span>
                <button
                  type="button"
                  onClick={loadAvailableInstallations}
                  disabled={loadingAvailable}
                  className="text-[11px] text-purple-600 hover:text-purple-700 font-semibold flex items-center gap-1"
                >
                  <RefreshCw className={`w-3 h-3 ${loadingAvailable ? 'animate-spin' : ''}`} />
                  Check again
                </button>
              </div>

              {loadingAvailable ? (
                <div className="py-8 text-center bg-slate-50 rounded-xl border border-dashed border-slate-200 space-y-2">
                  <RefreshCw className="w-5 h-5 text-purple-600 animate-spin mx-auto" />
                  <p className="text-xs text-slate-600 font-medium">Detecting installed GitHub accounts & organizations...</p>
                </div>
              ) : availableInstallations.length === 0 ? (
                <div className="p-4 bg-amber-50/70 border border-amber-200 rounded-xl text-center space-y-2">
                  <AlertCircle className="w-5 h-5 text-amber-600 mx-auto" />
                  <p className="text-xs font-semibold text-amber-900">No active installations detected on GitHub</p>
                  <p className="text-[11px] text-amber-700 leading-relaxed">
                    Install the GitHub App on your personal account or organization first.
                  </p>
                  <button
                    onClick={handleLaunchGitHubInstall}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-purple-600 hover:bg-purple-700 text-white rounded-lg text-xs font-bold shadow-xs transition mt-1"
                    title="Install GitHub App in the same tab"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                    Install GitHub App
                  </button>
                </div>
              ) : (
                <div className="space-y-2.5 max-h-64 overflow-y-auto pr-1">
                  {availableInstallations.map((inst) => {
                    const isAlreadyConnected = inst.is_connected || installations.some(i => i.installation_id === inst.installation_id);
                    const isBusy = connectingInstId === inst.installation_id;

                    return (
                      <div
                        key={inst.installation_id}
                        className="flex flex-col sm:flex-row sm:items-center justify-between p-3.5 bg-slate-50 hover:bg-purple-50/30 border border-slate-200 rounded-xl gap-3 transition"
                      >
                        <div className="flex items-center gap-3">
                          {inst.account_avatar_url ? (
                            <img
                              src={inst.account_avatar_url}
                              alt={inst.account_login}
                              className="w-10 h-10 rounded-lg border border-slate-200 bg-white"
                            />
                          ) : (
                            <div className="w-10 h-10 rounded-lg bg-slate-900 text-white flex items-center justify-center font-bold text-sm">
                              {inst.account_login?.charAt(0).toUpperCase()}
                            </div>
                          )}
                          <div>
                            <div className="flex items-center gap-2">
                              <span className="text-xs font-bold text-slate-900">{inst.account_login}</span>
                              <span className="px-1.5 py-0.5 bg-slate-200 text-slate-700 text-[10px] font-semibold rounded">
                                {inst.account_type || 'User'}
                              </span>
                              {isAlreadyConnected && (
                                <span className="px-1.5 py-0.5 bg-emerald-100 text-emerald-800 text-[10px] font-bold rounded">
                                  Connected
                                </span>
                              )}
                            </div>
                            <div className="text-[11px] text-slate-500 mt-0.5 flex items-center gap-2">
                              <span>ID: <code className="font-mono">{inst.installation_id}</code></span>
                              <span>•</span>
                              <span>{inst.repository_selection === 'all' ? 'All repositories' : 'Selected repositories'}</span>
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center gap-2 self-end sm:self-auto">
                          {isAlreadyConnected ? (
                            <button
                              type="button"
                              onClick={() => handleViewRepositories(inst.account_login)}
                              className="px-3 py-1.5 text-xs font-bold text-slate-700 bg-white hover:bg-slate-100 border border-slate-200 rounded-lg shadow-2xs transition flex items-center gap-1"
                            >
                              View Repositories
                              <ArrowRight className="w-3.5 h-3.5 text-purple-600" />
                            </button>
                          ) : (
                            <button
                              type="button"
                              onClick={() => handle1ClickConnect(inst.installation_id, inst.account_login)}
                              disabled={isBusy}
                              className="px-3.5 py-1.5 text-xs font-bold text-white bg-purple-600 hover:bg-purple-700 disabled:opacity-50 rounded-lg shadow-xs transition flex items-center gap-1.5"
                            >
                              {isBusy ? (
                                <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                              ) : (
                                <Check className="w-3.5 h-3.5" />
                              )}
                              Connect & View Repos
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Direct Link to GitHub for New Account / Repos */}
            <div className="p-3 bg-purple-50/60 rounded-xl border border-purple-100 text-xs flex items-center justify-between gap-3">
              <div>
                <p className="font-semibold text-purple-950">Install on another account?</p>
                <p className="text-[11px] text-purple-700">Add organizations or select additional repositories on GitHub.</p>
              </div>
              <button
                type="button"
                onClick={handleLaunchGitHubInstall}
                className="px-3 py-1.5 text-xs font-semibold text-purple-700 hover:text-purple-800 bg-white border border-purple-200 rounded-lg shadow-2xs transition shrink-0 flex items-center gap-1"
                title="Configure on GitHub in the same tab"
              >
                <ExternalLink className="w-3 h-3" />
                Configure on GitHub
              </button>
            </div>

            {/* Optional Collapsible Manual Entry Fallback */}
            <div className="pt-2 border-t border-slate-100 text-xs">
              <button
                type="button"
                onClick={() => setShowManualForm(!showManualForm)}
                className="text-slate-500 hover:text-slate-700 font-medium text-[11px] flex items-center gap-1"
              >
                <span>{showManualForm ? '▼ Hide manual entry' : '▶ Advanced: Connect manually with Installation ID'}</span>
              </button>

              {showManualForm && (
                <form onSubmit={handleConnectInstallation} className="space-y-3 mt-3 pt-3 border-t border-slate-100">
                  <div>
                    <label className="font-semibold text-slate-700 block mb-1">GitHub Account / Organization Login *</label>
                    <input
                      type="text"
                      required
                      placeholder="e.g. Droid-users"
                      value={manualAccountLogin}
                      onChange={(e) => setManualAccountLogin(e.target.value)}
                      className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-purple-500 text-xs"
                    />
                  </div>
                  <div>
                    <label className="font-semibold text-slate-700 block mb-1">Installation ID *</label>
                    <input
                      type="number"
                      required
                      placeholder="e.g. 182454704"
                      value={manualInstId}
                      onChange={(e) => setManualInstId(e.target.value)}
                      className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg font-mono focus:outline-none focus:ring-1 focus:ring-purple-500 text-xs"
                    />
                  </div>
                  <div className="flex justify-end pt-1">
                    <button
                      type="submit"
                      disabled={connecting || !manualInstId || !manualAccountLogin}
                      className="px-3.5 py-1.5 text-xs font-semibold text-white bg-slate-800 hover:bg-slate-900 rounded-lg transition"
                    >
                      {connecting ? 'Connecting...' : 'Connect Manually'}
                    </button>
                  </div>
                </form>
              )}
            </div>

            <div className="flex items-center justify-end pt-2 border-t border-slate-100">
              <button
                type="button"
                onClick={() => setConnectModalOpen(false)}
                className="px-4 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 rounded-lg transition"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal: Installing GitHub App Active Overlay */}
      {installingPopupActive && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-xs p-4 animate-in fade-in">
          <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 max-w-md w-full p-6 text-center space-y-4">
            <div className="w-14 h-14 bg-purple-100 text-purple-700 rounded-2xl flex items-center justify-center mx-auto animate-pulse">
              <GitHubIcon className="w-8 h-8" />
            </div>

            <div>
              <h3 className="text-base font-bold text-slate-900">Installing GitHub App...</h3>
              <p className="text-xs text-slate-500 mt-1.5 leading-relaxed">
                Complete the repository selection in the opened GitHub window. As soon as you click <strong className="text-slate-800">Install</strong> or <strong className="text-slate-800">Save</strong> on GitHub, this window will automatically detect your repositories and close.
              </p>
            </div>

            <div className="flex items-center justify-center gap-2 text-xs text-purple-700 font-semibold bg-purple-50 py-2.5 px-3 rounded-xl border border-purple-100">
              <RefreshCw className="w-4 h-4 animate-spin text-purple-600" />
              <span>Waiting for approval on GitHub...</span>
            </div>

            <div className="pt-2">
              <button
                type="button"
                onClick={() => {
                  if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
                  if (popupRef.current && !popupRef.current.closed) {
                    try {
                      popupRef.current.close();
                    } catch (_) {}
                  }
                  setInstallingPopupActive(false);
                }}
                className="text-xs font-semibold text-slate-500 hover:text-slate-700 px-3 py-1.5 rounded-lg transition"
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default GitHubIntegrationPage;
