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

  salesforceSignInUrl(nextPath = '/', sandbox = false) {
    const query = new URLSearchParams({ next: nextPath, ...(sandbox ? { sandbox: 'true' } : {}) });
    return `${BACKEND_API_URL}/auth/salesforce/start?${query}`;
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

  async listCompanies() {
    return await api('/companies');
  },

  async createCompany(payload) {
    return await api('/companies', { method: 'POST', body: JSON.stringify(payload) });
  },

  async setCompanyActive(companyId, isActive) {
    return await api(`/companies/${encodeURIComponent(companyId)}/active`, {
      method: 'PATCH',
      body: JSON.stringify({ is_active: isActive })
    });
  },

  async openApprovalFromLink(requestId, token, company = null) {
    return await api('/approvals/link/exchange', {
      method: 'POST',
      body: JSON.stringify({ request_id: requestId, token, company })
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

  async getSalesforceAuthorizeUrl(env = 'sandbox', connectionId = null, orgDomain = '') {
    const params = { env };
    if (connectionId) params.connection_id = connectionId;
    if (orgDomain && orgDomain.trim()) params.org_domain = orgDomain.trim();
    const query = new URLSearchParams(params);
    return await api(`/connectors/salesforce/authorize?${query}`);
  },

  async getJiraAuthorizeUrl(connectionId = null) {
    const query = connectionId ? `?${new URLSearchParams({ connection_id: connectionId })}` : '';
    return await api(`/connectors/jira/authorize${query}`);
  },

  async getJiraSitesToSave(selection) {
    return await api(`/connectors/jira/sites/${encodeURIComponent(selection)}`);
  },

  async saveJiraSites(selection, cloudIds) {
    return await api(`/connectors/jira/sites/${encodeURIComponent(selection)}`, {
      method: 'POST',
      body: JSON.stringify({ cloud_ids: cloudIds })
    });
  },

  async getSalesforceOrgRequest() {
    return await api('/connectors/salesforce/org-request');
  },

  async requestSalesforceOrg(orgId, reason) {
    return await api('/connectors/salesforce/request-org-change', {
      method: 'POST',
      body: JSON.stringify({ new_org_id: orgId, reason: reason || null })
    });
  },

  async approveSalesforceOrg(orgId, planHash) {
    return await api('/connectors/salesforce/approve-org-change', {
      method: 'POST',
      body: JSON.stringify({ new_org_id: orgId, plan_hash: planHash })
    });
  },

  async setDefaultConnection(provider, connectionId) {
    return await api(`/connectors/${encodeURIComponent(provider)}/default`, {
      method: 'POST',
      body: JSON.stringify({ connection_id: connectionId })
    });
  },

  async testSavedConnection(connectionId) {
    return await api(`/connectors/connections/${encodeURIComponent(connectionId)}/test`, { method: 'POST' });
  },

  async renameSavedConnection(connectionId, label) {
    return await api(`/connectors/connections/${encodeURIComponent(connectionId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ label })
    });
  },

  async disconnectSavedConnection(connectionId) {
    return await api(`/connectors/connections/${encodeURIComponent(connectionId)}`, { method: 'DELETE' });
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
  }
};
