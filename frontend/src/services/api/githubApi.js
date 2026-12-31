import { api } from './httpClient';

export const githubApi = {
  async getGitHubIntegrationStatus() {
    return await api('/github/status');
  },

  async getGitHubSetupUrl() {
    return await api('/github/setup-url');
  },

  async getGitHubInstallations() {
    return await api('/github/installations');
  },

  async getAvailableGitHubInstallations() {
    return await api('/github/available-installations');
  },

  async completeGitHubInstallationCallback(installationId, setupAction = 'install', state = null) {
    return await api('/github/installations/callback', {
      method: 'POST',
      body: JSON.stringify({
        installation_id: installationId,
        setup_action: setupAction,
        state: state
      })
    });
  },

  async startGitHubLink() {
    return await api('/github/link/start');
  },

  async getGitHubChoices(selection) {
    return await api(`/github/link/choices/${encodeURIComponent(selection)}`);
  },

  async linkGitHubChoice(selection, installationId) {
    return await api(`/github/link/choices/${encodeURIComponent(selection)}`, {
      method: 'POST',
      body: JSON.stringify({ installation_id: installationId })
    });
  },

  async registerInstallation(payload) {
    return await api('/tenant/installations', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
  },

  async getGitHubInstallationDetails(installationId) {
    return await api(`/github/installations/${installationId}`);
  },

  async syncGitHubInstallation(installationId) {
    return await api(`/github/installations/${installationId}/sync`, { method: 'POST' });
  },

  async disconnectGitHubInstallation(installationId) {
    return await api(`/github/installations/${installationId}`, { method: 'DELETE' });
  },

  async getTenantRepositories(params = {}) {
    const cleanParams = new URLSearchParams();
    if (params.search) cleanParams.append('search', params.search);
    if (params.installation_id) cleanParams.append('installation_id', params.installation_id);
    if (params.is_active !== undefined && params.is_active !== null) {
      cleanParams.append('is_active', params.is_active);
    }
    const qs = cleanParams.toString();
    return await api(`/tenant/repositories${qs ? `?${qs}` : ''}`);
  },

  async updateRepositoryStatus(repositoryId, isActive) {
    return await api(`/tenant/repositories/${repositoryId}/status`, {
      method: 'PATCH',
      body: JSON.stringify({ is_active: isActive })
    });
  },

  async getProjectRepositoryMappings(projectKey) {
    return await api(`/tenant/projects/${projectKey}/repositories`);
  },

  async createProjectRepositoryMapping(projectKey, payload) {
    return await api(`/tenant/projects/${projectKey}/repositories`, {
      method: 'POST',
      body: JSON.stringify(payload)
    });
  },

  async updateProjectRepositoryMapping(projectKey, repositoryId, payload) {
    return await api(`/tenant/projects/${projectKey}/repositories/${repositoryId}`, {
      method: 'PUT',
      body: JSON.stringify(payload)
    });
  },

  async removeProjectRepositoryMapping(projectKey, repositoryId) {
    return await api(`/tenant/projects/${projectKey}/repositories/${repositoryId}`, {
      method: 'DELETE'
    });
  },

  async resolveTicketRepository(projectKey, preferredRepoId = null) {
    return await api(`/tenant/projects/${projectKey}/resolve`, {
      method: 'POST',
      body: JSON.stringify({ preferred_repo_id: preferredRepoId })
    });
  },

  async stageCodeExecutionPlan(payload) {
    return await api('/code-execution/plan', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
  },

  async approveCodeExecutionPlan(payload) {
    return await api('/code-execution/approve', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
  },

  async executeCodeTask(payload) {
    const body = typeof payload === 'string' ? { task_id: payload } : (payload || {});
    return await api('/code-execution/execute', {
      method: 'POST',
      body: JSON.stringify(body)
    });
  },

  async publishCodePullRequest(payload) {
    const body = typeof payload === 'string' ? { task_id: payload } : (payload || {});
    return await api('/code-execution/publish-pr', {
      method: 'POST',
      body: JSON.stringify(body)
    });
  },

  async getCodeTask(taskId) {
    return await api(`/code-execution/tasks/${taskId}`);
  },

  async getCodeTaskForTicket(ticketId) {
    return await api(`/code-execution/ticket/${ticketId}`);
  },

  async getCodeTaskPrStatus(taskId) {
    return await api(`/code-execution/tasks/${taskId}/pr-status`);
  },

  async getTicketEngineeringPlan(ticketId) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/engineering-plan`);
  },

  async generateTicketEngineeringPlan(ticketId, payload = {}) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/engineering-plan`, {
      method: 'POST',
      body: JSON.stringify(payload)
    });
  },

  async getTicketEngineeringPlanVersions(ticketId) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/engineering-plan/versions`);
  },

  async getEngineeringPlanById(ticketId, planId) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/engineering-plan/${planId}`);
  },

  async requestEngineeringPlanRevision(ticketId, planId, comments) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/engineering-plan/${planId}/request-revision`, {
      method: 'POST',
      body: JSON.stringify({ comments })
    });
  },

  async approveEngineeringPlan(ticketId, planId, comments = 'Approved engineering approach.') {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/engineering-plan/${planId}/approve`, {
      method: 'POST',
      body: JSON.stringify({ comments })
    });
  },

  async rejectEngineeringPlan(ticketId, planId, comments = 'Rejected by reviewer.') {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/engineering-plan/${planId}/reject`, {
      method: 'POST',
      body: JSON.stringify({ comments })
    });
  },

  async validateEngineeringPlan(ticketId, planId) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/engineering-plan/${planId}/validate`, {
      method: 'POST'
    });
  },

  async authorizeCodeImplementation(ticketId, planId, comments = 'Authorized implementation in isolated workspace.') {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/implementation/authorize`, {
      method: 'POST',
      body: JSON.stringify({ plan_id: planId, comments })
    });
  },

  async startCodeImplementation(ticketId, sessionId = null) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/implementation/start`, {
      method: 'POST',
      body: JSON.stringify(sessionId ? { session_id: sessionId } : {})
    });
  },

  async getLatestImplementationSession(ticketId) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/implementation/session/latest`);
  },

  async getImplementationSession(ticketId, sessionId) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/implementation/session/${sessionId}`);
  },

  async getImplementationDiffs(ticketId, sessionId) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/implementation/session/${sessionId}/diffs`);
  },

  async requestImplementationCorrection(ticketId, sessionId, feedback) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/implementation/session/${sessionId}/request-correction`, {
      method: 'POST',
      body: JSON.stringify({ feedback })
    });
  },

  async cancelImplementationSession(ticketId, sessionId) {
    const cleanId = String(ticketId).toUpperCase().trim();
    return await api(`/tickets/${cleanId}/implementation/session/${sessionId}/cancel`, {
      method: 'POST'
    });
  }
};
