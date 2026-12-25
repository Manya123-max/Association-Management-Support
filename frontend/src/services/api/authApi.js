import { api, BACKEND_API_URL } from './httpClient';

export const authApi = {
  async getSignInMethods() {
    return await api('/auth/providers').catch(() => ({ local: true, salesforce: false }));
  },

  async getCurrentUser() {
    return await api('/auth/me');
  },

  async login(email, password) {
    return await api('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password })
    });
  },

  async logout() {
    return await api('/auth/logout', { method: 'POST' }).catch(() => ({ status: 'signed_out' }));
  },

  async changePassword(currentPassword, newPassword) {
    return await api('/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword })
    });
  },

  salesforceSignInUrl(nextPath = '/') {
    return `${BACKEND_API_URL}/auth/salesforce/start?next=${encodeURIComponent(nextPath)}`;
  },

  async listConsoleUsers() {
    return await api('/auth/users');
  },

  async createConsoleUser(payload) {
    return await api('/auth/users', { method: 'POST', body: JSON.stringify(payload) });
  },

  async setConsoleUserRole(userId, roleOverride) {
    return await api(`/auth/users/${userId}/role`, {
      method: 'PATCH',
      body: JSON.stringify({ role_override: roleOverride })
    });
  },

  async setConsoleUserActive(userId, isActive) {
    return await api(`/auth/users/${userId}/active`, {
      method: 'PATCH',
      body: JSON.stringify({ is_active: isActive })
    });
  },

  async resyncConsoleUserRole(userId) {
    return await api(`/auth/users/${userId}/resync-role`, { method: 'POST' });
  },

  async openApprovalFromLink(requestId, token) {
    return await api('/approvals/link/exchange', {
      method: 'POST',
      body: JSON.stringify({ request_id: requestId, token })
    });
  },

  async getMyApprovals() {
    return await api('/approvals/mine').catch(() => []);
  },

  async getApproverDirectory({ projectKey = null, requesterEmail = null, refresh = false } = {}) {
    const params = new URLSearchParams();
    if (projectKey) params.append('project_key', projectKey);
    if (requesterEmail) params.append('requester_email', requesterEmail);
    if (refresh) params.append('refresh', 'true');
    const qs = params.toString();
    return await api(`/approvals/directory${qs ? `?${qs}` : ''}`);
  },

  async refreshApproverDirectory() {
    return await api('/approvals/directory/refresh', { method: 'POST' });
  },

  async decideApproval(requestId, { decision, comments = null, expectedPlanHash = null }) {
    if (!requestId) throw new Error('requestId is required');
    return await api(`/approvals/${requestId}/decision`, {
      method: 'POST',
      body: JSON.stringify({
        decision,
        comments,
        expected_plan_hash: expectedPlanHash
      })
    });
  },

  async getMyProfile() {
    return await api('/profile/me');
  },

  async updateMyProfile(payload) {
    return await api('/profile/me', {
      method: 'PATCH',
      body: JSON.stringify(payload)
    });
  },

  async getPlatformConnectors() {
    return await api('/connectors');
  },

  async getSalesforceAuthorizeUrl(env = 'sandbox') {
    return await api(`/connectors/salesforce/authorize?env=${encodeURIComponent(env)}`);
  },

  async getJiraAuthorizeUrl() {
    return await api('/connectors/jira/authorize');
  },

  async connectJiraWithToken(payload) {
    return await api('/connectors/jira/token', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
  },

  async testPlatformConnector(provider) {
    return await api(`/connectors/${encodeURIComponent(provider)}/test`, {
      method: 'POST'
    });
  },

  async disconnectPlatformConnector(provider) {
    return await api(`/connectors/${encodeURIComponent(provider)}`, {
      method: 'DELETE'
    });
  }
};
