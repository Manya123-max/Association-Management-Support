const BACKEND_API_URL = '/api/v1';

export class ApiError extends Error {
  constructor(status, message) {
    let formatted = 'An unexpected error occurred.';
    if (typeof message === 'string') {
      formatted = message;
    } else if (message && typeof message === 'object') {
      formatted = message.detail || message.message || message.error || JSON.stringify(message);
    }
    if (formatted === '[object Object]') {
      formatted = 'Operation execution failed. Please check system logs.';
    }
    super(formatted);
    this.status = status;
    this.name = 'ApiError';
  }
}

function getAuthHeaders() {
  // The session is an httpOnly cookie sent automatically with every request. A Bearer token is
  // still accepted for API clients. The old X-API-Key path is gone: those keys were hardcoded
  // in the backend and have been removed.
  const headers = {};
  const token = localStorage.getItem('nexus_token') || sessionStorage.getItem('nexus_token');
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  return headers;
}

async function api(path, opts = {}) {
  const isFormData = typeof FormData !== 'undefined' && opts.body instanceof FormData;
  const headers = {
    ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
    ...getAuthHeaders(),
    ...opts.headers
  };
  const res = await fetch(`${BACKEND_API_URL}${path}`, {
    credentials: 'include',
    ...opts,
    headers
  });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const json = await res.json();
      if (typeof json.detail === 'string') {
        msg = json.detail;
      } else if (Array.isArray(json.detail)) {
        msg = json.detail.map(d => d.msg || d.message || JSON.stringify(d)).join('; ');
      } else if (json.detail && typeof json.detail === 'object') {
        msg = json.detail.message || json.detail.error || JSON.stringify(json.detail);
      } else if (json.error) {
        msg = typeof json.error === 'string' ? json.error : (json.error.message || JSON.stringify(json.error));
      } else if (json.message) {
        msg = typeof json.message === 'string' ? json.message : JSON.stringify(json.message);
      } else {
        msg = JSON.stringify(json);
      }
    } catch {
      msg = (await res.text().catch(() => '')) || res.statusText;
    }
    throw new ApiError(res.status, typeof msg === 'string' ? msg : JSON.stringify(msg));
  }
  return res.json();
}

const extractDescriptionText = (desc) => {
  if (!desc) return '';
  if (typeof desc === 'string') return desc;
  if (desc.content && Array.isArray(desc.content)) {
    return desc.content.map(p => {
      if (p.content && Array.isArray(p.content)) {
        return p.content.map(t => t.text || '').join('');
      }
      return '';
    }).filter(Boolean).join('\n');
  }
  return '';
};

export const sanitizeTicket = (t) => {
  if (!t) return null;
  const cleanId = String(t.id || t.key || '').trim().toUpperCase();
  const rawTitle = t.title !== undefined ? t.title : (t.summary !== undefined ? t.summary : (t.fields?.summary || `Ticket ${cleanId}`));
  const titleStr = typeof rawTitle === 'string' ? rawTitle : (typeof rawTitle === 'object' ? extractDescriptionText(rawTitle) || JSON.stringify(rawTitle) : String(rawTitle || ''));
  const rawSummary = t.summary !== undefined ? t.summary : (t.description !== undefined ? t.description : extractDescriptionText(t.fields?.description || ''));
  const summaryStr = typeof rawSummary === 'string' ? rawSummary : (typeof rawSummary === 'object' ? extractDescriptionText(rawSummary) || JSON.stringify(rawSummary) : String(rawSummary || ''));
  const reporterStr = typeof t.reporter === 'object' ? (t.reporter?.displayName || t.reporter?.name || t.reporter?.emailAddress || 'Jira User') : String(t.reporter || 'Jira User');
  const assigneeStr = typeof t.assignee === 'object' ? (t.assignee?.displayName || t.assignee?.name || 'Unassigned') : String(t.assignee || 'Unassigned');
  const severityStr = typeof t.severity === 'object' ? (t.severity?.name || 'Medium') : String(t.severity || t.priority || 'Medium');

  return {
    ...t,
    id: cleanId,
    key: cleanId,
    title: titleStr || `Ticket ${cleanId}`,
    summary: summaryStr || titleStr || `Ticket ${cleanId}`,
    description: summaryStr || '',
    reporter: reporterStr,
    assignee: assigneeStr,
    severity: severityStr,
    clusterName: typeof t.clusterName === 'string' ? t.clusterName : String(t.clusterName || 'Cluster 1: Identity, Access & User Lifecycle'),
    specialistAgent: typeof t.specialistAgent === 'string' ? t.specialistAgent : String(t.specialistAgent || t.agentAssigned || 'IdentityAccessAgent')
  };
};

// Live state cache populated via Jira & Salesforce backend APIs
let liveTicketsCache = [];

const PRIORITY_ORDER = {
  P1: 1,
  P2: 2,
  P3: 3,
  P4: 4,
  Critical: 1,
  Highest: 1,
  High: 2,
  Medium: 3,
  Low: 4,
  Lowest: 5
};

export function formatSalesforceUrl(id, rawUrl, instanceUrl) {
  let cleanUrl = String(rawUrl || "").trim();
  let cleanId = String(id || "").trim();

  if (cleanUrl && cleanUrl.startsWith("http")) {
    return cleanUrl;
  }

  if (instanceUrl && cleanId) {
    const host = instanceUrl.replace(/^https?:\/\//, '').replace(/\/$/, '');
    return `https://${host}/lightning/r/${cleanId}/view`;
  }

  return cleanUrl || "";
}

export const apiService = {
  async getProjects() {
    const data = await api('/tickets/projects');
    if (data && data.projects && Array.isArray(data.projects)) {
      return data.projects;
    }
    return [];
  },

  async toggleProjectEnabled(projectKey, enabled = true) {
    return await api(`/tickets/projects/${projectKey}/enable`, {
      method: 'PATCH',
      body: JSON.stringify({ enabled })
    });
  },

  async getSyncStatus() {
    return await api('/sync/status').catch(() => ({ status: 'unreachable', is_connected: false, last_synced_at: null }));
  },

  subscribeToEvents(onEvent) {
    let isClosed = false;
    let controller = null;
    let reconnectTimer = null;

    const connect = async () => {
      if (isClosed) return;
      controller = new AbortController();

      try {
        const res = await fetch(`${BACKEND_API_URL}/events/stream`, {
          method: 'GET',
          headers: {
            ...getAuthHeaders(),
            Accept: 'text/event-stream'
          },
          signal: controller.signal
        });

        if (!res.ok || !res.body) {
          throw new Error(`SSE connection failed with status ${res.status}`);
        }

        const reader = res.body.getReader();
        const decoder = new TextDecoder('utf-8');
        let buffer = '';
        let dataLines = [];

        while (!isClosed) {
          const { value, done } = await reader.read();
          if (done) break;

          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split('\n');
          buffer = lines.pop() ?? '';

          for (const rawLine of lines) {
            const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine;
            if (line === '') {
              if (dataLines.length > 0) {
                const rawData = dataLines.join('\n');
                dataLines = [];
                try {
                  const payload = JSON.parse(rawData);
                  if (onEvent) onEvent(payload);
                } catch (_) {}
              }
            } else if (line.startsWith('data:')) {
              const valuePart = line.slice(5);
              dataLines.push(valuePart.startsWith(' ') ? valuePart.slice(1) : valuePart);
            }
          }
        }
      } catch (err) {
        if (!isClosed && err?.name !== 'AbortError') {
          console.warn('SSE stream status check:', err);
        }
      } finally {
        controller = null;
        if (!isClosed) {
          reconnectTimer = setTimeout(connect, 3000);
        }
      }
    };

    connect();

    return () => {
      isClosed = true;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (controller) {
        controller.abort();
        controller = null;
      }
    };
  },

  async getTickets(filters = {}) {
    const isForce = filters.force || filters.forceRefresh;
    const projKey = filters.projectKey || filters.project || '';

    const params = new URLSearchParams();
    if (projKey && projKey !== 'ALL') params.append('project_key', projKey);
    if (filters.status && filters.status !== 'ALL') params.append('status_filter', filters.status);
    if (filters.search) params.append('search', filters.search);
    if (isForce) params.append('force_refresh', 'true');

    const endpoint = `/tickets?${params.toString()}`;
    const data = await api(endpoint).catch(() => ({ tickets: [] }));

    if (data && data.tickets && Array.isArray(data.tickets)) {
      const sanitized = data.tickets.map(sanitizeTicket).filter(Boolean);
      liveTicketsCache = sanitized;
      let result = [...sanitized];
      if (filters.severity && filters.severity !== 'ALL') {
        result = result.filter(t => t.severity === filters.severity || t.operationalPriority === filters.severity);
      }
      return result;
    }

    liveTicketsCache = [];
    return [];
  },

  async getTicketById(ticketId, force = false) {
    if (!ticketId) return null;
    const cleanId = String(ticketId).toUpperCase().trim();

    // Check memory cache first if force is false
    if (!force) {
      const cached = liveTicketsCache.find(t => (t?.id && String(t.id).toUpperCase() === cleanId) || (t?.key && String(t.key).toUpperCase() === cleanId));
      if (cached) return sanitizeTicket(cached);
    }

    // Attempt 1: Fetch directly from /tickets/${cleanId} endpoint
    try {
      const t = await api(`/tickets/${cleanId}`);
      if (t && (t.id || t.key)) {
        const ticketObj = sanitizeTicket(t);
        const idx = liveTicketsCache.findIndex(cached => (cached?.id && String(cached.id).toUpperCase() === cleanId));
        if (idx >= 0) {
          liveTicketsCache[idx] = ticketObj;
        } else {
          liveTicketsCache.push(ticketObj);
        }
        return ticketObj;
      }
    } catch (_) {}

    // Attempt 2: Fetch directly from /jira/issues/${cleanId} endpoint
    try {
      const data = await api(`/jira/issues/${cleanId}`);
      if (data && data.key) {
        const fields = data.fields || {};
        const summary = fields.summary || `Jira Ticket ${cleanId}`;
        const rawStatus = fields.status?.name || "Open";
        const rawStatusLower = rawStatus.toLowerCase();
        const isJiraResolved = rawStatusLower === 'resolved' || rawStatusLower === 'done' || rawStatusLower === 'closed';

        const comments = fields.comment?.comments || [];
        let sfdcCaseId = "";
        let sfdcUrl = "";
        let isResolvedByClaude = false;

        if (isJiraResolved) {
          comments.forEach(c => {
            const bodyText = extractDescriptionText(c.body);
            if (bodyText && (
              bodyText.includes("Salesforce Case ID") || 
              bodyText.includes("Salesforce ID") || 
              bodyText.includes("Claude SDK Agent") || 
              bodyText.includes("AI Agent Resolution") || 
              bodyText.includes("Resolution Plan Approved")
            )) {
              isResolvedByClaude = true;
              const match = bodyText.match(/(500[A-Za-z0-9]+|01I[A-Za-z0-9]+|00N[A-Za-z0-9]+|a04[A-Za-z0-9]+|001[A-Za-z0-9]+|00Q[A-Za-z0-9]+)/);
              if (match) sfdcCaseId = match[0];
              const urlMatch = bodyText.match(/https:\/\/[^\s\)\n]+/);
              if (urlMatch) sfdcUrl = urlMatch[0];
            }
          });
        }

        const realSfUrl = sfdcUrl || (sfdcCaseId ? formatSalesforceUrl(sfdcCaseId, sfdcUrl) : "");

        const rawTicketObj = {
          id: data.key,
          jiraUrl: data.jira_url || data.self || `/browse/${data.key}`,
          title: summary,
          projectKey: (data.key.split('-')[0] || '').toUpperCase(),
          projectName: fields.project?.name || data.key.split('-')[0],
          severity: fields.priority?.name || "Medium",
          operationalPriority: "P2",
          requiresApproval: rawStatusLower === 'awaiting approval' || rawStatusLower === 'pending approval',
          status: isJiraResolved ? "Resolved" : rawStatus,
          assignee: fields.assignee?.displayName || "Unassigned",
          reporter: fields.reporter?.displayName || "Jira User",
          agentAssigned: "AI Reasoner",
          source: "Jira Support Sync",
          sfdcCaseId: sfdcCaseId,
          sfdcUrl: realSfUrl,
          createdAt: fields.created ? new Date(fields.created).toLocaleString() : "Recently",
          updatedAt: fields.updated ? new Date(fields.updated).toLocaleString() : "Just now",
          tags: ["Support-Ticket"],
          summary: extractDescriptionText(fields.description) || summary,
          isResolvedByClaude: isResolvedByClaude || isJiraResolved
        };

        const ticketObj = sanitizeTicket(rawTicketObj);

        // Update memory cache
        const idx = liveTicketsCache.findIndex(t => t.id.toUpperCase() === cleanId);
        if (idx >= 0) {
          liveTicketsCache[idx] = ticketObj;
        } else {
          liveTicketsCache.push(ticketObj);
        }
        return ticketObj;
      }
    } catch (e) {
      console.warn(`Could not fetch ticket ${cleanId} from backend:`, e);
    }

    // Fallback: reload full tickets list if direct fetch failed
    try {
      const all = await this.getTickets({ force: true });
      const foundInAll = all.find(t => t.id.toUpperCase() === cleanId);
      if (foundInAll) return foundInAll;
    } catch (_) {}

    return null;
  },

  async approveAgentAction(ticketId, payload = {}) {
    const cleanId = String(ticketId).toUpperCase().trim();
    let planHash = payload?.plan_hash || payload?.planHash || (typeof payload === 'string' ? payload : null);

    // If plan_hash is missing, proactively fetch staged plan to extract plan_hash
    if (!planHash) {
      try {
        const pending = await this.getPendingPlan(cleanId);
        if (pending?.plan_hash) {
          planHash = pending.plan_hash;
        }
      } catch (err) {
        try {
          const planRes = await this.getTicketPlan(cleanId);
          if (planRes?.plan_hash) {
            planHash = planRes.plan_hash;
          } else if (planRes?.plan?.plan_hash) {
            planHash = planRes.plan.plan_hash;
          }
        } catch (e) {
          console.warn(`Could not extract plan_hash for ${cleanId}:`, e);
        }
      }
    }

    const body = {
      issue_key: cleanId,
      ...(typeof payload === 'object' ? payload : {}),
      plan_hash: planHash || ""
    };

    const data = await api(`/tickets/${cleanId}/approve`, {
      method: 'POST',
      body: JSON.stringify(body)
    });

    // Treat 'needs_human' as a valid operational escalation, NOT an approval error
    if (data.status === 'needs_human') {
      await this.getTickets({ forceRefresh: true }).catch(() => {});
      return {
        success: true,
        escalated: true,
        status: 'needs_human',
        ticketId: cleanId,
        message: data.detail || data.error || 'Execution unverified. Escalated to Needs Human for manual review.',
        data
      };
    }

    if (data.status !== 'completed' && data.status !== 'approved' && data.status !== 'success') {
      throw new Error(data.error || data.detail || `Approval failed with status: ${data.status}`);
    }

    const realSfId = data.results?.sf_id || data.results?.salesforce_id || data.salesforce_id || data.salesforce_result?.salesforce_id || data.salesforce_result?.id || "";
    const realSfUrl = realSfId ? formatSalesforceUrl(realSfId, data.results?.url || data.url || data.salesforce_result?.url) : "";
    await this.getTickets({ forceRefresh: true }).catch(() => {});
    return { success: true, ticketId: cleanId, sfdcUrl: realSfUrl, sfdcCaseId: realSfId, data };
  },

  async resolveTicketViaClaude(ticketId) {
    const result = await api(`/jira/issues/${ticketId}/resolve-with-claude`, {
      method: 'POST'
    });
    await this.getTickets({ forceRefresh: true });
    return { success: true, result };
  },

  async getAgentRuns() {
    return await api('/agents/runs');
  },

  async getAutonomousPerformance() {
    return await api('/agents/performance');
  },

  async getAgentRunForTicket(ticketId) {
    return await api(`/agents/runs/ticket/${ticketId}`);
  },

  openInChrome(url) {
    if (!url) return;
    window.open(url, '_blank', 'noopener,noreferrer');
  },

  async resolveTicketViaAgent(ticketId) {
    return this.resolveTicketViaClaude(ticketId);
  },

  formatSalesforceUrl(id, rawUrl) {
    return formatSalesforceUrl(id, rawUrl);
  },

  // ---------------------------------------------------------------- Console sign-in

  async getSignInMethods() {
    return await api('/auth/providers').catch(() => ({ local: true, salesforce: false }));
  },

  async getCurrentUser() {
    return await api('/auth/me');
  },

  async login(email, password, workspace) {
    return await api('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password, workspace })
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

  // `where` is {} for the usual login page, { env } or { my_domain }, and { again } to pick another user.
  salesforceSignInUrl(nextPath = '/', where = {}) {
    return `${BACKEND_API_URL}/auth/salesforce/start?${new URLSearchParams({ next: nextPath, ...where })}`;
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

  // ---------------------------------------------------------------- Human approval routing
  // Approvers are resolved by the backend from the connected Salesforce org and Jira account.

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

  async getTicketGuidance(issueKey) {
    if (!issueKey) return null;
    const cleanKey = String(issueKey).toUpperCase().trim();
    return await api(`/tickets/${cleanKey}/guidance`).catch(() => null);
  },

  async getManualGuide(issueKey) {
    if (!issueKey) return null;
    const cleanKey = String(issueKey).toUpperCase().trim();
    return await api(`/tickets/${cleanKey}/manual-guide`).catch(() => null);
  },

  async getPlaybooks() {
    return await api('/tickets/playbooks').catch(() => ({ playbooks: [] }));
  },

  async resetTicketPassword(issueKey, payload) {
    if (!issueKey) throw new Error("issueKey is required");
    const cleanKey = String(issueKey).toUpperCase().trim();
    return await api(`/tickets/${cleanKey}/reset-password`, {
      method: 'POST',
      body: JSON.stringify(payload)
    });
  },

  async getTicketPlan(issueKey) {
    const data = await api(`/tickets/${issueKey}/plan`).catch(() => null);
    if (!data || data.plan_exists === false || data.status === 'NO_PLAN') return null;
    return {
      ...data,
      proposed_steps: data.proposed_steps || data.proposed_plan || [],
      requires_approval: data.requires_approval !== undefined ? data.requires_approval : (data.status === 'PENDING_APPROVAL' || data.classification?.is_complex),
      security_warning: data.security_warning || data.classification?.complexity_reason || '',
      plan_summary: data.plan_summary || data.classification?.complexity_reason || 'Proposed resolution plan',
      agent_assigned: data.agent_assigned || 'AI Resolution Agent'
    };
  },

  async getPendingPlan(issueKey) {
    if (!issueKey) throw new Error("issueKey is required");
    const cleanKey = String(issueKey).toUpperCase().trim();
    return await api(`/tickets/${cleanKey}/pending-plan`);
  },

  async processTicket(issueKey) {
    if (!issueKey) throw new Error("issueKey is required");
    const cleanKey = String(issueKey).toUpperCase().trim();
    return await api(`/tickets/${cleanKey}/process`, {
      method: "POST"
    });
  },

  async approvePlan(issueKey, payload = {}) {
    const cleanKey = String(issueKey).toUpperCase().trim();
    let body = typeof payload === 'string' ? { plan_hash: payload } : { ...(payload || {}) };
    body.issue_key = cleanKey;
    if (!body.plan_hash) {
      try {
        const pending = await this.getPendingPlan(cleanKey);
        if (pending?.plan_hash) body.plan_hash = pending.plan_hash;
      } catch (_) {
        try {
          const planRes = await this.getTicketPlan(cleanKey);
          if (planRes?.plan_hash) body.plan_hash = planRes.plan_hash;
          else if (planRes?.plan?.plan_hash) body.plan_hash = planRes.plan.plan_hash;
        } catch (_) {}
      }
    }
    return await api(`/tickets/${cleanKey}/approve`, {
      method: "POST",
      body: JSON.stringify(body)
    });
  },


  async rejectPlan(issueKey, reason = "Manual review required") {
    return await api(`/tickets/${issueKey}/reject`, {
      method: "POST",
      body: JSON.stringify({ reason })
    });
  },

  async getTicketApexContext(issueKey) {
    const cleanKey = String(issueKey).toUpperCase().trim();
    return await api(`/tickets/${cleanKey}/apex-context`);
  },

  async getTicketApexDiagnosis(issueKey, includeRuntime = true) {
    const cleanKey = String(issueKey).toUpperCase().trim();
    return await api(`/tickets/${cleanKey}/apex-diagnosis?include_runtime=${Boolean(includeRuntime)}`);
  },

  async getTicketSalesforceRuntimeAnalysis(issueKey, logId = null) {
    const cleanKey = String(issueKey).toUpperCase().trim();
    const query = logId ? `?log_id=${encodeURIComponent(logId)}` : '';
    return await api(`/tickets/${cleanKey}/salesforce-runtime-analysis${query}`);
  },


  async resetTicket(issueKey) {
    const cleanId = String(issueKey).toUpperCase().trim();
    liveTicketsCache = liveTicketsCache.filter(t => t.id.toUpperCase() !== cleanId);
    const res = await api(`/tickets/${cleanId}/reset`, {
      method: "POST"
    });
    await this.getTickets({ forceRefresh: true }).catch(() => {});
    return res;
  },

  async addCustomTicket(ticketData) {
    const payload = {
      project_key: ticketData.project_key || ticketData.projectKey || undefined,
      summary: ticketData.summary,
      description: ticketData.description,
      issue_type: ticketData.issue_type || ticketData.issueType || "Task",
      priority: ticketData.priority || "Medium",
      labels: ticketData.labels || ["Support-Ticket"]
    };
    const result = await api('/jira/issues', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
    await this.getTickets({ forceRefresh: true });
    return result;
  },

  async simulateInflux() {
    return await this.processAutonomousQueue().catch(() => null);
  },

  async getAgents() {
    const data = await api('/agents').catch(() => null);
    if (Array.isArray(data)) return data;
    return [];
  },

  async getAuditLogs() {
    const runs = await api('/agents/runs').catch(() => ({ runs: [] }));
    return runs.runs || [];
  },

  async getNotifications() {
    return await api('/notifications');
  },

  async getUnreadNotificationCount() {
    const data = await api('/notifications/unread-count');
    return data.unread_count || 0;
  },

  async markNotificationRead(notifId) {
    if (!notifId) return;
    return await api(`/notifications/${notifId}/read`, { method: "POST" });
  },

  async markAllNotificationsRead() {
    return await api('/notifications/read-all', { method: "POST" });
  },

  async clearStaleNotifications() {
    return await api('/notifications/clear-stale', { method: "POST" });
  },

  async processAutonomousQueue() {
    return await api('/agents/queue/process', { method: "POST" });
  },

  async sanitizeLogs(payload = {}) {
    return await api('/agents/log-sanitizer/sanitize', {
      method: "POST",
      body: JSON.stringify(payload)
    });
  },

  async createSalesforceVisit(payload = {}) {
    return await api('/salesforce/create-visit', {
      method: "POST",
      body: JSON.stringify(payload)
    });
  },

  async createSalesforceRecord(payload = {}) {
    return await api('/salesforce/records', {
      method: "POST",
      body: JSON.stringify(payload)
    });
  },

  openUrlInBrowser(url) {
    return this.openInChrome(url);
  },

  async getAnalyticsOverview(timeRange = '30d', startDate = null, endDate = null) {
    const params = new URLSearchParams();
    if (timeRange) params.append('time_range', timeRange);
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);
    return await api(`/analytics/overview?${params.toString()}`);
  },

  async getSystemHealth() {
    return await api('/analytics/health');
  },

  async getQueueStatus() {
    return await api('/agents/queue/status');
  },

  async triggerAutonomousQueue() {
    return await api('/agents/queue/process', { method: 'POST' });
  },

  async orchestrateTicket(issueKey) {
    return await api(`/agents/orchestrate/${issueKey}`, { method: 'POST' });
  },

  // --- GitHub App & Multi-Tenant Repository Registry ---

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

  // Code Execution & GitHub Engineering (Phase 5, 6, 7)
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

  // --- Phase 4B: AI Engineering Planner ---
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

  // Controlled Code Implementation (Phase 4C)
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
  },

  // Historical Effort Analysis & Agent Benchmark
  async uploadHistoricalTicketsSheet(file) {
    const formData = new FormData();
    formData.append('file', file);
    return await api('/effort-analysis/upload', {
      method: 'POST',
      body: formData
    });
  },

  async listEffortDatasets() {
    return await api('/effort-analysis/datasets');
  },

  async getEffortDataset(datasetId, limit = 200, offset = 0) {
    return await api(`/effort-analysis/datasets/${datasetId}?limit=${limit}&offset=${offset}`);
  },

  async getActualAgentBenchmark() {
    return await api('/effort-analysis/agent-benchmark');
  },

  async getSimilarTicketMatches(datasetId, minSimilarity = 0.15, topK = 5) {
    return await api(`/effort-analysis/datasets/${datasetId}/similar-matches?min_similarity=${minSimilarity}&top_k=${topK}`);
  },

  async getEffortOverviewV2(datasetId, filters = {}) {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([k, v]) => {
      if (v && v !== 'ALL') params.set(k, v);
    });
    const qs = params.toString();
    return await api(`/effort-analysis/datasets/${datasetId}/overview${qs ? `?${qs}` : ''}`);
  },

  async getEffortTicketDrilldown(datasetId, ticketId) {
    return await api(`/effort-analysis/datasets/${datasetId}/tickets/${encodeURIComponent(ticketId)}`);
  },

  async deleteEffortDataset(datasetId) {
    return await api(`/effort-analysis/datasets/${datasetId}`, { method: 'DELETE' });
  },

  async getEffortPredictions(datasetId) {
    return await api(`/effort-analysis/datasets/${datasetId}/predictions`);
  },

  async getTicketPredictionEvidence(datasetId, ticketId) {
    return await api(`/effort-analysis/datasets/${datasetId}/tickets/${encodeURIComponent(ticketId)}/prediction`);
  },

  async recordTicketActualOutcome(datasetId, ticketId, payload) {
    return await api(`/effort-analysis/datasets/${datasetId}/tickets/${encodeURIComponent(ticketId)}/actual-outcome`, {
      method: 'POST',
      body: JSON.stringify(payload)
    });
  },

  async getPredictionModels() {
    return await api('/effort-analysis/predictions/models');
  },

  async evaluatePredictionModels() {
    return await api('/effort-analysis/predictions/evaluate', { method: 'POST' });
  },

  // Profile Settings & Platform Connectors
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

  async getSalesforceAuthorizeUrl({ env = 'sandbox', myDomain = '' } = {}) {
    const query = new URLSearchParams({ env });
    if (myDomain.trim()) query.set('my_domain', myDomain.trim());
    return await api(`/connectors/salesforce/authorize?${query}`);
  },

  async getJiraAuthorizeUrl(siteUrl = '') {
    const query = siteUrl.trim() ? `?${new URLSearchParams({ site_url: siteUrl.trim() })}` : '';
    return await api(`/connectors/jira/authorize${query}`);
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


