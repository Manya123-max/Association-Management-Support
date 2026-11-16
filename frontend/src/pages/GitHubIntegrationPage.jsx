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
  Code
} from 'lucide-react';
import { apiService } from '../services/apiService';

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
  const [selectedProjectKey, setSelectedProjectKey] = useState('JIRA');
  const [projectMappings, setProjectMappings] = useState([]);
  const [mappingsLoading, setMappingsLoading] = useState(false);

  // Modal & Notification state
  const [disconnectModalOpen, setDisconnectModalOpen] = useState(false);
  const [targetDisconnectInst, setTargetDisconnectInst] = useState(null);
  const [addMappingModalOpen, setAddMappingModalOpen] = useState(false);
  const [notification, setNotification] = useState(null);

  // Mapping Form State
  const [newMappingRepoId, setNewMappingRepoId] = useState('');
  const [newMappingPriority, setNewMappingPriority] = useState(1);
  const [newMappingIsPrimary, setNewMappingIsPrimary] = useState(false);
  const [newMappingBranchRule, setNewMappingBranchRule] = useState('feature/{ticket_id}');
  const [newMappingAutoPR, setNewMappingAutoPR] = useState(true);
  const [newMappingAllowMulti, setNewMappingAllowMulti] = useState(false);

  const showNotification = (type, message) => {
    setNotification({ type, message });
    setTimeout(() => setNotification(null), 5000);
  };

  const loadAllData = useCallback(async () => {
    setLoading(true);
    try {
      const [statusRes, instRes, repoRes] = await Promise.all([
        apiService.getGitHubIntegrationStatus().catch(() => null),
        apiService.getGitHubInstallations().catch(() => ({ installations: [] })),
        apiService.getTenantRepositories().catch(() => ({ repositories: [] }))
      ]);

      setStatusInfo(statusRes);
      setInstallations(instRes?.installations || []);
      setRepositories(repoRes?.repositories || []);

      if (instRes?.installations?.length > 0) {
        setSelectedInstallation(instRes.installations[0]);
      }
    } catch (err) {
      showNotification('error', `Failed to load GitHub integration data: ${err.message}`);
    } finally {
      setLoading(false);
    }
  }, []);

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
            <a
              href={`https://github.com/apps/${statusInfo.app_slug}/installations/new`}
              target="_blank"
              rel="noreferrer"
              className="flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold text-white bg-purple-600 rounded-lg hover:bg-purple-700 shadow-xs transition"
            >
              <ExternalLink className="w-3.5 h-3.5" />
              Install GitHub App
            </a>
          )}
        </div>
      </div>

      {/* Grid: Installation Status & Overview */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* App Configuration Status Card */}
        <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-slate-800 flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-purple-600" />
              GitHub App Status
            </h2>
            <span className={`px-2 py-0.5 rounded-full text-[11px] font-bold ${
              statusInfo?.configured ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'
            }`}>
              {statusInfo?.configured ? 'Configured & Active' : 'Setup Required'}
            </span>
          </div>

          <div className="space-y-2 text-xs">
            <div className="flex justify-between py-1.5 border-b border-slate-100">
              <span className="text-slate-500">App Slug:</span>
              <span className="font-mono font-medium text-slate-700">{statusInfo?.app_slug || 'ams-code-engineering'}</span>
            </div>
            <div className="flex justify-between py-1.5 border-b border-slate-100">
              <span className="text-slate-500">App ID Configured:</span>
              <span className="font-semibold text-slate-700">{statusInfo?.app_id_configured ? 'Yes' : 'No'}</span>
            </div>
            <div className="flex justify-between py-1.5 border-b border-slate-100">
              <span className="text-slate-500">Private Key:</span>
              <span className="font-semibold text-slate-700">{statusInfo?.private_key_configured ? 'Loaded (PEM)' : 'Missing'}</span>
            </div>
            <div className="flex justify-between py-1.5">
              <span className="text-slate-500">Webhook Secret:</span>
              <span className="font-semibold text-slate-700">{statusInfo?.webhook_secret_configured ? 'Configured' : 'Missing'}</span>
            </div>
          </div>

          {statusInfo?.setup_instructions && (
            <div className="p-3 bg-amber-50 rounded-lg border border-amber-200 text-amber-900 text-xs flex gap-2">
              <AlertCircle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
              <span>{statusInfo.setup_instructions}</span>
            </div>
          )}
        </div>

        {/* Connected Installations Card */}
        <div className="lg:col-span-2 bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-slate-800 flex items-center gap-2">
              <Radio className="w-4 h-4 text-purple-600" />
              Connected GitHub Installations ({installations.length})
            </h2>
          </div>

          {installations.length === 0 ? (
            <div className="text-center py-8 px-4 bg-slate-50 rounded-lg border border-dashed border-slate-200">
              <GitHubIcon className="w-8 h-8 text-slate-300 mx-auto mb-2" />
              <p className="text-xs font-semibold text-slate-700">No GitHub installations connected yet.</p>
              <p className="text-[11px] text-slate-500 mt-1 max-w-sm mx-auto">
                Install the AMS Code Engineering GitHub App on your GitHub organization or account to authorize repositories.
              </p>
            </div>
          ) : (
            <div className="space-y-3">
              {installations.map((inst) => (
                <div
                  key={inst.id}
                  className="flex flex-col sm:flex-row sm:items-center justify-between p-3.5 bg-slate-50/70 border border-slate-200/80 rounded-xl gap-3"
                >
                  <div className="flex items-center gap-3">
                    <div className="w-9 h-9 rounded-lg bg-slate-900 text-white flex items-center justify-center font-bold text-sm">
                      {inst.account_login?.charAt(0).toUpperCase()}
                    </div>
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-bold text-slate-900">{inst.account_login}</span>
                        <span className="px-1.5 py-0.5 bg-slate-200 text-slate-700 text-[10px] font-semibold rounded">
                          {inst.account_type}
                        </span>
                        <span className="px-1.5 py-0.5 bg-emerald-100 text-emerald-800 text-[10px] font-bold rounded">
                          Active
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-500 flex items-center gap-3 mt-0.5">
                        <span>Installation ID: <code className="font-mono">{inst.installation_id}</code></span>
                        <span>•</span>
                        <span>{inst.repositories_count || 0} repositories synchronized</span>
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 self-end sm:self-auto">
                    <button
                      onClick={() => handleSyncInstallation(inst.installation_id)}
                      disabled={syncing}
                      className="px-3 py-1.5 text-xs font-semibold text-purple-700 bg-purple-50 hover:bg-purple-100 rounded-lg border border-purple-200 transition flex items-center gap-1.5"
                    >
                      <RefreshCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} />
                      Sync Repos
                    </button>
                    <button
                      onClick={() => {
                        setTargetDisconnectInst(inst);
                        setDisconnectModalOpen(true);
                      }}
                      className="px-2.5 py-1.5 text-xs font-semibold text-rose-600 hover:bg-rose-50 rounded-lg border border-rose-200 transition"
                      title="Disconnect Installation"
                    >
                      Disconnect
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Repository Registry Section */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="p-5 border-b border-slate-200 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <h2 className="text-sm font-bold text-slate-800 flex items-center gap-2">
              <GitBranch className="w-4 h-4 text-purple-600" />
              Authorized Repositories Registry ({filteredRepositories.length})
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Stable GitHub repository identities and active status governance.
            </p>
          </div>

          {/* Search & Active filter */}
          <div className="flex items-center gap-3">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                placeholder="Search repositories or language..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="pl-8 pr-3 py-1.5 text-xs bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-purple-500 w-56"
              />
            </div>

            <div className="flex items-center border border-slate-200 rounded-lg overflow-hidden bg-slate-50 text-xs font-medium">
              <button
                onClick={() => setActiveFilter('all')}
                className={`px-2.5 py-1.5 ${activeFilter === 'all' ? 'bg-white text-purple-700 font-bold shadow-xs' : 'text-slate-600'}`}
              >
                All
              </button>
              <button
                onClick={() => setActiveFilter('active')}
                className={`px-2.5 py-1.5 ${activeFilter === 'active' ? 'bg-white text-purple-700 font-bold shadow-xs' : 'text-slate-600'}`}
              >
                Active
              </button>
              <button
                onClick={() => setActiveFilter('inactive')}
                className={`px-2.5 py-1.5 ${activeFilter === 'inactive' ? 'bg-white text-purple-700 font-bold shadow-xs' : 'text-slate-600'}`}
              >
                Inactive
              </button>
            </div>
          </div>
        </div>

        {/* Repository Table */}
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="bg-slate-50/70 border-b border-slate-200 text-[11px] font-bold text-slate-500 uppercase tracking-wider">
                <th className="py-3 px-4">Repository</th>
                <th className="py-3 px-4">GitHub ID</th>
                <th className="py-3 px-4">Visibility</th>
                <th className="py-3 px-4">Language</th>
                <th className="py-3 px-4">Default Branch</th>
                <th className="py-3 px-4">Last Synced</th>
                <th className="py-3 px-4 text-center">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-xs">
              {filteredRepositories.length === 0 ? (
                <tr>
                  <td colSpan="7" className="text-center py-8 text-slate-400">
                    No repositories found matching your filter criteria.
                  </td>
                </tr>
              ) : (
                filteredRepositories.map((repo) => (
                  <tr key={repo.id} className="hover:bg-slate-50/60 transition">
                    <td className="py-3 px-4">
                      <div className="font-semibold text-slate-800 flex items-center gap-1.5">
                        <Code className="w-3.5 h-3.5 text-purple-600 shrink-0" />
                        <span>{repo.full_name}</span>
                      </div>
                      <span className="text-[10px] text-slate-400">Owner: {repo.owner || '—'}</span>
                    </td>
                    <td className="py-3 px-4 font-mono text-[11px] text-slate-500">
                      {repo.github_repo_id}
                    </td>
                    <td className="py-3 px-4">
                      <span className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase ${
                        repo.visibility === 'public'
                          ? 'bg-blue-50 text-blue-700 border border-blue-200'
                          : 'bg-slate-100 text-slate-700 border border-slate-200'
                      }`}>
                        {repo.visibility || (repo.is_private ? 'private' : 'public')}
                      </span>
                    </td>
                    <td className="py-3 px-4">
                      {repo.primary_language ? (
                        <span className="px-2 py-0.5 bg-purple-50 text-purple-700 rounded text-[10px] font-semibold border border-purple-100">
                          {repo.primary_language}
                        </span>
                      ) : (
                        <span className="text-slate-400 text-[10px]">—</span>
                      )}
                    </td>
                    <td className="py-3 px-4 font-mono text-[11px] text-slate-600">
                      {repo.default_branch || 'main'}
                    </td>
                    <td className="py-3 px-4 text-slate-500 text-[11px]">
                      {repo.last_synced_at ? new Date(repo.last_synced_at).toLocaleString() : 'Never'}
                    </td>
                    <td className="py-3 px-4 text-center">
                      <button
                        onClick={() => handleToggleRepoStatus(repo)}
                        className={`px-2.5 py-1 rounded-full text-[11px] font-bold transition ${
                          repo.is_active
                            ? 'bg-emerald-100 text-emerald-800 hover:bg-emerald-200'
                            : 'bg-slate-100 text-slate-500 hover:bg-slate-200'
                        }`}
                      >
                        {repo.is_active ? 'Active' : 'Inactive'}
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Jira Project Mapping Section */}
      <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <h2 className="text-sm font-bold text-slate-800 flex items-center gap-2">
              <Layers className="w-4 h-4 text-purple-600" />
              Jira Project-to-Repository Mappings
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Configure which repositories Jira tickets are authorized to target.
            </p>
          </div>

          <div className="flex items-center gap-2">
            <div className="flex items-center gap-1.5">
              <span className="text-xs font-semibold text-slate-600">Project:</span>
              <input
                type="text"
                value={selectedProjectKey}
                onChange={(e) => setSelectedProjectKey(e.target.value.toUpperCase())}
                placeholder="e.g. JIRA"
                className="px-2.5 py-1 text-xs font-mono font-bold bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-purple-500 w-24 text-center"
              />
            </div>

            <button
              onClick={() => setAddMappingModalOpen(true)}
              className="px-3 py-1.5 text-xs font-semibold text-white bg-purple-600 rounded-lg hover:bg-purple-700 shadow-xs transition flex items-center gap-1"
            >
              <Plus className="w-3.5 h-3.5" />
              Add Mapping
            </button>
          </div>
        </div>

        {/* Mappings List */}
        {mappingsLoading ? (
          <div className="text-center py-8 text-xs text-slate-400">Loading mappings...</div>
        ) : projectMappings.length === 0 ? (
          <div className="text-center py-8 px-4 bg-slate-50 rounded-lg border border-dashed border-slate-200">
            <Layers className="w-8 h-8 text-slate-300 mx-auto mb-2" />
            <p className="text-xs font-semibold text-slate-700">No repositories mapped to project {selectedProjectKey}.</p>
            <p className="text-[11px] text-slate-500 mt-1">
              Map an authorized repository to allow AI agents to resolve tickets under this Jira project.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {projectMappings.map((m) => (
              <div
                key={m.id}
                className="p-4 bg-slate-50/70 border border-slate-200/80 rounded-xl flex flex-col sm:flex-row sm:items-center justify-between gap-3"
              >
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-bold text-slate-900">
                      {m.repository?.full_name || m.repository_id}
                    </span>
                    {m.is_primary && (
                      <span className="px-1.5 py-0.5 bg-amber-100 text-amber-800 text-[10px] font-bold rounded">
                        Primary Codebase
                      </span>
                    )}
                    <span className="px-1.5 py-0.5 bg-purple-100 text-purple-700 text-[10px] font-semibold rounded">
                      Priority {m.priority}
                    </span>
                    {m.allow_multi_project_mapping && (
                      <span className="px-1.5 py-0.5 bg-blue-100 text-blue-700 text-[10px] font-semibold rounded">
                        Multi-Project Allowed
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-slate-500 flex items-center gap-3">
                    <span>Branch: <code className="font-mono text-purple-700">{m.branch_mapping_rule}</code></span>
                    <span>•</span>
                    <span>Auto-PR: {m.auto_pr_enabled ? 'Enabled' : 'Disabled'}</span>
                  </div>
                </div>

                <div className="flex items-center gap-2 self-end sm:self-auto">
                  <button
                    onClick={() => handleRemoveMapping(m.repository_id)}
                    className="p-1.5 text-slate-400 hover:text-rose-600 hover:bg-rose-50 rounded-lg transition"
                    title="Remove Mapping"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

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
    </div>
  );
}

export default GitHubIntegrationPage;
