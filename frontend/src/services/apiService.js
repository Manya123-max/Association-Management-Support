const BACKEND_API_URL = '/api/v1';

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
    this.name = 'ApiError';
  }
}

function getAuthHeaders() {
  const headers = {};
  const apiKey = localStorage.getItem('nexus_api_key') || sessionStorage.getItem('nexus_api_key') || 'nexus_admin_key_2026';
  const token = localStorage.getItem('nexus_token') || sessionStorage.getItem('nexus_token');
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  } else if (apiKey) {
    headers['X-API-Key'] = apiKey;
  }
  return headers;
}

async function api(path, opts = {}) {
  const headers = {
    'Content-Type': 'application/json',
    ...getAuthHeaders(),
    ...opts.headers
  };
  const res = await fetch(`${BACKEND_API_URL}${path}`, {
    ...opts,
    headers
  });
  if (!res.ok) {
    const body = await res.text().catch(() => '');
    throw new ApiError(res.status, body || res.statusText);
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

  let domain = "";
  if (instanceUrl && instanceUrl.startsWith("http")) {
    try { domain = new URL(instanceUrl).hostname; } catch (e) {}
  }
  if (!domain && cleanUrl.startsWith("http")) {
    try { domain = new URL(cleanUrl).hostname; } catch (e) {}
  }
  if (!domain) {
    domain = "login.salesforce.com";
  }

  if (!id && !rawUrl) return `https://${domain}/lightning/page/home`;

  const isMock = (str) => {
    if (!str) return false;
    const upper = str.toUpperCase();
    return (
      upper.includes("XX") ||
      upper.includes("MOCK") ||
      upper.includes("DEMO") ||
      upper.includes("REC") ||
      upper.includes("000000") ||
      upper.includes("TMP")
    );
  };

  if (cleanUrl.startsWith("http") && !isMock(cleanUrl)) {
    return cleanUrl;
  }

  if (cleanId && !isMock(cleanId) && (cleanId.length === 15 || cleanId.length === 18)) {
    if (cleanId.startsWith("00Q")) return `https://${domain}/lightning/r/Lead/${cleanId}/view`;
    if (cleanId.startsWith("001")) return `https://${domain}/lightning/r/Account/${cleanId}/view`;
    if (cleanId.startsWith("003")) return `https://${domain}/lightning/r/Contact/${cleanId}/view`;
    if (cleanId.startsWith("500")) return `https://${domain}/lightning/r/Case/${cleanId}/view`;
    if (cleanId.startsWith("a0")) return `https://${domain}/lightning/r/Cycle_Plan__c/${cleanId}/view`;
    if (cleanId.startsWith("a1")) return `https://${domain}/lightning/r/Cycle_Plan_Target__c/${cleanId}/view`;
    return `https://${domain}/lightning/r/${cleanId}/view`;
  }

  if (cleanUrl.startsWith("http")) {
    const match = cleanUrl.match(/\/lightning\/[ro]\/([a-zA-Z0-9_]+)\//);
    if (match && match[1]) {
      return `https://${domain}/lightning/o/${match[1]}/home`;
    }
  }

  if (cleanId.startsWith("500")) return `https://${domain}/lightning/o/Case/home`;
  if (cleanId.startsWith("001")) return `https://${domain}/lightning/o/Account/home`;
  if (cleanId.startsWith("00Q")) return `https://${domain}/lightning/o/Lead/home`;
  if (cleanId.startsWith("a0")) return `https://${domain}/lightning/o/Cycle_Plan__c/home`;

  return `https://${domain}/lightning/page/home`;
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
    const eventSource = new EventSource('/api/v1/events/stream');
    eventSource.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data);
        if (onEvent) onEvent(payload);
      } catch (_) {}
    };
    eventSource.onerror = (err) => {
      console.warn('SSE EventSource status check:', err);
    };
    return () => eventSource.close();
  },

  async getTickets(filters = {}) {
    const isForce = filters.force || filters.forceRefresh;
    const projKey = filters.projectKey || filters.project || '';
    
    const params = new URLSearchParams();
    if (projKey && projKey !== 'ALL') params.append('project_key', projKey);
    if (filters.status && filters.status !== 'ALL') params.append('status', filters.status);
    if (filters.search) params.append('search', filters.search);
    if (isForce) params.append('force_refresh', 'true');

    const endpoint = `/tickets?${params.toString()}`;
    const data = await api(endpoint).catch(() => ({ tickets: [] }));

    if (data && data.tickets && Array.isArray(data.tickets)) {
      liveTicketsCache = data.tickets;
      let result = [...data.tickets];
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
      const cached = liveTicketsCache.find(t => t.id.toUpperCase() === cleanId);
      if (cached) return cached;
    }

    // Fetch directly from backend REST endpoint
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

        comments.forEach(c => {
          const bodyText = extractDescriptionText(c.body);
          if (bodyText && (
            bodyText.includes("Salesforce Case ID") || 
            bodyText.includes("Salesforce ID") || 
            bodyText.includes("Claude SDK Agent") || 
            bodyText.includes("AI Agent Resolution") || 
            bodyText.includes("Resolution Plan Approved")
          )) {
            if (isJiraResolved) isResolvedByClaude = true;
            const match = bodyText.match(/(500[A-Za-z0-9]+|01I[A-Za-z0-9]+|00N[A-Za-z0-9]+|a04[A-Za-z0-9]+|001[A-Za-z0-9]+|00Q[A-Za-z0-9]+)/);
            if (match) sfdcCaseId = match[0];
            const urlMatch = bodyText.match(/https:\/\/[^\s\)\n]+/);
            if (urlMatch) sfdcUrl = urlMatch[0];
          }
        });

        const realSfUrl = sfdcCaseId ? formatSalesforceUrl(sfdcCaseId, sfdcUrl) : "";

        const ticketObj = {
          id: data.key,
          jiraUrl: `https://forcecloudlabs-team.atlassian.net/browse/${data.key}`,
          title: summary,
          projectKey: (data.key.split('-')[0] || 'KAN').toUpperCase(),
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

  async approveAgentAction(ticketId) {
    const data = await api(`/tickets/${ticketId}/approve`, {
      method: 'POST'
    });

    if (data.status !== 'completed' && data.status !== 'approved' && data.status !== 'success') {
      throw new Error(data.error || data.detail || `Approval failed with status: ${data.status}`);
    }

    const realSfId = data.results?.sf_id || data.results?.salesforce_id || data.salesforce_id || data.salesforce_result?.salesforce_id || data.salesforce_result?.id || "";
    const realSfUrl = realSfId ? formatSalesforceUrl(realSfId, data.results?.url || data.url || data.salesforce_result?.url) : "";
    await this.getTickets({ forceRefresh: true }).catch(() => {});
    return { success: true, ticketId, sfdcUrl: realSfUrl, sfdcCaseId: realSfId, data };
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

  async getTicketPlan(issueKey) {
    const data = await api(`/tickets/${issueKey}/plan`);
    if (!data) return null;
    return {
      ...data,
      proposed_steps: data.proposed_steps || data.proposed_plan || [],
      requires_approval: data.requires_approval !== undefined ? data.requires_approval : (data.status === 'PENDING_APPROVAL' || data.classification?.is_complex),
      security_warning: data.security_warning || data.classification?.complexity_reason || '',
      plan_summary: data.plan_summary || data.classification?.complexity_reason || 'Proposed resolution plan',
      agent_assigned: data.agent_assigned || 'AI Resolution Agent'
    };
  },

  async processTicket(issueKey) {
    if (!issueKey) throw new Error("issueKey is required");
    const cleanKey = String(issueKey).toUpperCase().trim();
    return await api(`/tickets/${cleanKey}/process`, {
      method: "POST"
    });
  },

  async approvePlan(issueKey, payload = {}) {
    const body = typeof payload === 'string' ? { plan_hash: payload } : (payload || {});
    return await api(`/tickets/${issueKey}/approve`, {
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

  async resetTicket(issueKey) {
    return await api(`/tickets/${issueKey}/reset`, {
      method: "POST"
    });
  },

  async addCustomTicket(ticketData) {
    const payload = {
      project_key: ticketData.project_key || ticketData.projectKey || "KAN",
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

  async executeIdentityTask(payload = {}) {
    return await api('/agents/identity/execute', {
      method: "POST",
      body: JSON.stringify(payload)
    });
  },

  async executeSchemaTask(payload = {}) {
    return await api('/agents/schema/execute', {
      method: "POST",
      body: JSON.stringify(payload)
    });
  },

  async executeDataOpsTask(payload = {}) {
    return await api('/agents/data-ops/execute', {
      method: "POST",
      body: JSON.stringify(payload)
    });
  },

  async sanitizeLogs(payload = {}) {
    return await api('/agents/log-sanitizer/sanitize', {
      method: "POST",
      body: JSON.stringify(payload)
    });
  },

  async renewInfraCert(payload = {}) {
    return await api('/agents/infra-cert/renew', {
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

  async openUrlInBrowser(url, browser = 'edge') {
    return await api('/salesforce/open-url', {
      method: "POST",
      body: JSON.stringify({ url, browser })
    });
  }
};

