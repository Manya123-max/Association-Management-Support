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
  const token = localStorage.getItem('nexus_token') || sessionStorage.getItem('nexus_token');
  const apiKey = localStorage.getItem('nexus_api_key') || sessionStorage.getItem('nexus_api_key');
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
    const rawText = await res.text().catch(() => '');
    let parsedMessage = res.statusText || `Request failed with status ${res.status}`;
    if (rawText) {
      try {
        const parsed = JSON.parse(rawText);
        parsedMessage = parsed.detail || parsed.error || parsed.message || rawText;
        if (typeof parsedMessage === 'object') {
          parsedMessage = JSON.stringify(parsedMessage);
        }
      } catch (_) {
        parsedMessage = rawText;
      }
    }
    throw new ApiError(res.status, parsedMessage);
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

  subscribeToEvents(onEvent, onError) {
    let aborted = false;
    let abortController = new AbortController();
    let reconnectTimeout = null;
    let reconnectAttempts = 0;
    const MAX_RECONNECT_ATTEMPTS = 5;
    const INITIAL_RETRY_DELAY = 1000;

    async function connect() {
      if (aborted) return;
      abortController = new AbortController();

      const authHeaders = getAuthHeaders();
      // If no credentials available, notify error callback without busy-waiting
      if (!authHeaders['Authorization'] && !authHeaders['X-API-Key']) {
        console.warn('SSE: No authentication credentials present for streaming.');
        if (onError) onError(new ApiError(401, 'No authentication credentials for SSE stream'));
        return;
      }

      try {
        const response = await fetch(`${BACKEND_API_URL}/events/stream`, {
          method: 'GET',
          headers: {
            'Accept': 'text/event-stream',
            'Cache-Control': 'no-cache',
            ...authHeaders
          },
          signal: abortController.signal
        });

        if (!response.ok) {
          const status = response.status;
          const body = await response.text().catch(() => '');
          if (status === 401 || status === 403) {
            console.error(`SSE Authentication failed (HTTP ${status}):`, body);
            if (onError) onError(new ApiError(status, body || 'Unauthorized SSE stream'));
            // Do not reconnect automatically on 401/403
            return;
          }
          throw new ApiError(status, `SSE Connection Error: ${response.statusText}`);
        }

        reconnectAttempts = 0; // Reset on successful HTTP 200 stream establishment

        const reader = response.body.getReader();
        const decoder = new TextDecoder('utf-8');
        let buffer = '';

        while (!aborted) {
          const { done, value } = await reader.read();
          if (done) {
            break;
          }

          buffer += decoder.decode(value, { stream: true });
          const parts = buffer.split('\n\n');
          buffer = parts.pop() || '';

          for (const block of parts) {
            const lines = block.split('\n');
            for (const line of lines) {
              const trimmed = line.trim();
              if (trimmed.startsWith('data:')) {
                const dataStr = trimmed.slice(5).trim();
                if (dataStr) {
                  try {
                    const payload = JSON.parse(dataStr);
                    if (onEvent) onEvent(payload);
                  } catch (_) {}
                }
              }
            }
          }
        }
      } catch (err) {
        if (aborted || err.name === 'AbortError') {
          return; // Deliberate teardown/unmount
        }
        console.warn('SSE stream disconnected:', err.message || err);
        if (onError) onError(err);

        // Exponential backoff reconnect
        if (!aborted && reconnectAttempts < MAX_RECONNECT_ATTEMPTS) {
          reconnectAttempts++;
          const delay = Math.min(INITIAL_RETRY_DELAY * Math.pow(1.5, reconnectAttempts), 15000);
          reconnectTimeout = setTimeout(connect, delay);
        }
      }
    }

    connect();

    return () => {
      aborted = true;
      if (reconnectTimeout) clearTimeout(reconnectTimeout);
      abortController.abort();
    };
  },

  async getTickets(filters = {}) {
    const isForce = filters.force || filters.forceRefresh;
    const projKey = filters.projectKey || filters.project || '';

    const params = new URLSearchParams();
    if (projKey && projKey !== 'ALL') params.append('project_key', projKey);
    if (filters.status && filters.status !== 'ALL') params.append('status', filters.status);
    if (filters.search) params.append('search', filters.search);
    if (filters.priority && filters.priority !== 'ALL') params.append('priority', filters.priority);
    if (filters.severity && filters.severity !== 'ALL') params.append('severity', filters.severity);
    if (filters.page) params.append('page', String(filters.page));
    if (filters.limit) params.append('limit', String(filters.limit));
    if (isForce) params.append('force_refresh', 'true');

    const queryStr = params.toString();
    const endpoint = `/tickets${queryStr ? `?${queryStr}` : ''}`;
    const data = await api(endpoint).catch((err) => {
      console.warn("Failed to fetch tickets from backend:", err.message);
      return { count: 0, total: 0, tickets: [] };
    });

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
      const cached = liveTicketsCache.find(t => t.id && t.id.toUpperCase() === cleanId);
      if (cached) return cached;
    }

    // 1. Fetch directly from backend ticket endpoint
    try {
      const ticket = await api(`/tickets/${cleanId}`);
      if (ticket && ticket.id) {
        const idx = liveTicketsCache.findIndex(t => t.id && t.id.toUpperCase() === cleanId);
        if (idx >= 0) liveTicketsCache[idx] = ticket;
        else liveTicketsCache.push(ticket);
        return ticket;
      }
    } catch (_) {}

    // 2. Fetch directly from backend Jira REST endpoint as fallback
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

        let isSimulated = false;
        let verificationFailed = false;

        comments.forEach(c => {
          const bodyText = extractDescriptionText(c.body);
          if (bodyText) {
            if (bodyText.includes("[SIMULATED EXECUTION]") || bodyText.includes("Simulation Mode") || bodyText.includes("Simulation mode")) {
              isSimulated = true;
            }
            if (bodyText.includes("[VERIFICATION FAILED]")) {
              verificationFailed = true;
            }
            if (bodyText.includes("Salesforce Case ID") ||
              bodyText.includes("Salesforce ID") ||
              bodyText.includes("Claude SDK Agent") ||
              bodyText.includes("AI Agent Resolution") ||
              bodyText.includes("Resolution Plan Approved")
            ) {
              if (isJiraResolved && !isSimulated && !verificationFailed) isResolvedByClaude = true;
              const match = bodyText.match(/(500[A-Za-z0-9]+|01I[A-Za-z0-9]+|00N[A-Za-z0-9]+|a04[A-Za-z0-9]+|001[A-Za-z0-9]+|00Q[A-Za-z0-9]+)/);
              if (match) sfdcCaseId = match[0];
              const urlMatch = bodyText.match(/https:\/\/[^\s\)\n]+/);
              if (urlMatch) sfdcUrl = urlMatch[0];
            }
          }
        });

        const realSfUrl = sfdcUrl || (sfdcCaseId ? formatSalesforceUrl(sfdcCaseId, sfdcUrl) : "");

        const ticketObj = {
          id: data.key,
          jiraUrl: data.jira_url || data.self || `/browse/${data.key}`,
          title: summary,
          projectKey: (data.key.split('-')[0] || '').toUpperCase(),
          projectName: fields.project?.name || data.key.split('-')[0],
          severity: fields.priority?.name || "Medium",
          operationalPriority: "P2",
          requiresApproval: rawStatusLower === 'awaiting approval' || rawStatusLower === 'pending approval',
          status: isSimulated ? "Simulated" : (verificationFailed ? "verification_failed" : (isJiraResolved ? "Resolved" : rawStatus)),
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
          isSimulated: isSimulated,
          verificationFailed: verificationFailed,
          isResolvedByClaude: (!isSimulated && !verificationFailed) && (isResolvedByClaude || isJiraResolved)
        };

        // Update memory cache
        const idx = liveTicketsCache.findIndex(t => t.id && t.id.toUpperCase() === cleanId);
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
      const foundInAll = all.find(t => t.id && t.id.toUpperCase() === cleanId);
      if (foundInAll) return foundInAll;
    } catch (_) {}

    return null;
  },

  async approveAgentAction(ticketId, actionDetails = {}) {
    let payload = typeof actionDetails === 'object' && actionDetails !== null ? { ...actionDetails } : {};

    // Ensure mandatory plan_hash is provided; auto-fetch staged plan if missing
    if (!payload.plan_hash) {
      try {
        const plan = await this.getTicketPlan(ticketId);
        if (plan?.plan_hash) {
          payload.plan_hash = plan.plan_hash;
        }
      } catch (_) {}
    }

    const data = await api(`/tickets/${ticketId}/approve`, {
      method: 'POST',
      body: JSON.stringify(payload)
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
    const data = await api(`/tickets/${issueKey}/plan`).catch(() => null);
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
      project_key: ticketData.project_key || ticketData.projectKey || "",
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

  openUrlInBrowser(url) {
    if (url) {
      window.open(url, '_blank', 'noopener,noreferrer');
    }
  }
};

