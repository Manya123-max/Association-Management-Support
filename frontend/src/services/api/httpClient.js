export const BACKEND_API_URL = '/api/v1';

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

export function getAuthHeaders() {
  // The session is an httpOnly cookie sent automatically with every request. A Bearer token is
  // still accepted for API clients.
  const headers = {};
  const token = localStorage.getItem('nexus_token') || sessionStorage.getItem('nexus_token');
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  return headers;
}

export async function api(path, opts = {}) {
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

export const extractDescriptionText = (desc) => {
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

export const PRIORITY_ORDER = {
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
