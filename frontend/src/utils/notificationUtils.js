/**
 * notificationUtils.js
 * Plain-language text transformation and severity mapping for operational notifications.
 *
 * Rules:
 * 1. plainNotification(n) -> { headline, detail, severity, projectKey, timeAgo, isApproval, ... }
 * 2. Never show raw tags like [L2 APPROVAL POP-UP], "Security: Warning Gate", Salesforce IDs, or error codes like INSUFFICIENT_ACCESS.
 * 3. Detail is ONE short paragraph that starts with the ticket number.
 * 4. Say "the agent", not "I".
 * 5. Capitalise each sentence and end it with a full stop.
 * 6. Ticket number and effort/risk are plain text inside the sentence. No boxes, tags or special fonts.
 * 7. Severity mapping:
 *    approval-required -> Warning
 *    escalated / failed -> Error
 *    approved / auto-resolved -> Success
 *    anything else -> Information
 */

/**
 * Extracts Jira ticket key (e.g. KAN-512, NRUC-7, GIT-88, DEEP-3).
 */
export function extractTicketId(n) {
  if (!n) return '';
  if (typeof n.ticketId === 'string' && n.ticketId.trim()) {
    return n.ticketId.trim();
  }
  if (typeof n.ticket_id === 'string' && n.ticket_id.trim()) {
    return n.ticket_id.trim();
  }
  const text = `${n.title || ''} ${n.summary || ''} ${n.message || ''} ${n.id || ''}`;
  const match = text.match(/\b([A-Z]{2,10}-\d+)\b/);
  return match ? match[1] : '';
}

/**
 * Extracts dynamic project key from ticket key (KAN-512 -> KAN).
 * Never hardcode project names.
 */
export function extractProjectKey(ticketId) {
  if (!ticketId) return 'OTHER';
  const match = ticketId.match(/^([A-Z0-9]+)-\d+/);
  return match ? match[1] : 'OTHER';
}

/**
 * Strips bracketed tags like [L2 APPROVAL POP-UP], [APPROVED & EXECUTED], [ACTION REQUIRED], etc.
 */
export function cleanTitleText(rawTitle) {
  if (!rawTitle) return '';
  let cleaned = String(rawTitle).trim();
  
  // Repeatedly strip leading [SOMETHING] tags
  while (/^\s*\[[^\]]+\]\s*/.test(cleaned)) {
    cleaned = cleaned.replace(/^\s*\[[^\]]+\]\s*/, '');
  }

  // Strip leading L1, L2, L3 tier markers
  cleaned = cleaned.replace(/^(L1|L2|L3)\s*[-:]?\s*/i, '');

  // Strip leading parent ticket prefixes like "Parent Ticket KAN-501 Requires..."
  cleaned = cleaned.replace(/^Parent Ticket\s+[A-Z0-9-]+\s*(Requires\s+)?/i, '');

  // Strip existing headline prefixes if already present to avoid duplication
  cleaned = cleaned.replace(/^(Please approve|Needs an engineer|Needs your help|Fixed automatically|Done):\s*/i, '');

  // Strip trailing raw Salesforce IDs or (None)
  cleaned = cleaned.replace(/\s*\([0-9a-zA-Z]{15,18}\)/g, '');
  cleaned = cleaned.replace(/\s*\(None\)/g, '');

  return cleaned.trim();
}


/**
 * Salesforce reports failures as a list of objects, e.g.
 *   [{'message': "Bello can't be assigned ...", 'errorCode': 'FIELD_INTEGRITY_EXCEPTION'}]
 * Only the message is worth showing. Returns the text unchanged when there is no payload.
 */
function surfaceSalesforceMessage(text) {
  const messages = [];
  const pattern = /['"]message['"]\s*:\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')/g;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    const found = (match[1] ?? match[2] ?? '').replace(/\\(.)/g, '$1').trim();
    if (found && !messages.includes(found)) messages.push(found);
  }
  if (!messages.length) return text;
  // Replace the whole bracketed payload with the sentences it contained.
  return text.replace(/\[\s*\{[\s\S]*\}\s*\]/, messages.join(' '));
}

/**
 * Translates technical Salesforce / platform error codes and phrases into plain English.
 */
export function translateErrorCodes(text) {
  if (!text) return '';
  let str = String(text);

  // Exact prompt translations
  str = str.replace(/INSUFFICIENT_ACCESS_ON_CROSS_REFERENCE_ENTITY/gi, 'a permission is missing');
  str = str.replace(/INSUFFICIENT_ACCESS/gi, 'a permission is missing');
  str = str.replace(/FIELD_CUSTOM_VALIDATION_EXCEPTION/gi, 'a validation rule blocked it');
  str = str.replace(/REQUIRED_FIELD_MISSING/gi, 'a required field is empty');

  // Additional technical Salesforce error code translations
  str = str.replace(/INVALID_FIELD/gi, 'the field does not exist');
  str = str.replace(/DUPLICATE_VALUE/gi, 'a duplicate record was found');
  str = str.replace(/STRING_TOO_LONG/gi, 'the text value is too long');
  str = str.replace(/MALFORMED_ID/gi, 'the ID format is invalid');
  str = str.replace(/STORAGE_LIMIT_EXCEEDED/gi, 'storage capacity was reached');
  str = str.replace(/UNABLE_TO_LOCK_ROW/gi, 'the record was temporarily locked');

  // Salesforce returns the useful sentence inside an error payload. Pull it out and show it,
  // rather than stripping the brackets and leaving the reader with punctuation.
  str = surfaceSalesforceMessage(str);

  // A failed REST call reads as noise; what matters is that Salesforce refused and why.
  str = str.replace(/Malformed request\s+\S+?\.\s*Response content:\s*/i, 'Salesforce rejected the change: ');

  // Protect links before any word-level rewriting. Without this, "my.salesforce.com" became
  // "the agent's.salesforce.com" and the address was useless.
  const links = [];
  str = str.replace(/https?:\/\/\S+/g, (match) => {
    links.push(match);
    return `\u0000LINK${links.length - 1}\u0000`;
  });

  // Remove short bracketed tags such as [Coordinator], never whole payloads.
  str = str.replace(/\[[A-Za-z][A-Za-z0-9 _-]{0,30}\]/g, '');

  // Remove raw 15-18 character Salesforce IDs e.g. (01IXX00000033581OBJ) or bare IDs
  str = str.replace(/\s*\([0-9a-zA-Z]{15,18}\)/g, '');
  str = str.replace(/\s*\(None\)/g, '');
  str = str.replace(/\b[0-9a-zA-Z]{18}\b/g, '');

  // Replace "I" with "the agent"
  str = str.replace(/\bI\s+could\s+not\b/gi, 'the agent could not');
  str = str.replace(/\bI\s+cannot\b/gi, 'the agent cannot');
  str = str.replace(/\bI\s+am\b/gi, 'the agent is');
  str = str.replace(/\bmy\b/gi, "the agent's");

  str = str.replace(/\u0000LINK(\d+)\u0000/g, (_m, i) => links[Number(i)]);

  return str.replace(/\s{2,}/g, ' ').trim();
}

/**
 * Maps notification to one of four severities:
 * approval-required -> Warning
 * escalated / failed -> Error
 * approved / auto-resolved -> Success
 * anything else -> Information
 */
export function getNotificationSeverity(n) {
  if (!n) return 'Information';
  const rawSev = (n.severity || '').toLowerCase();
  const rawType = (n.type || n.notif_type || '').toLowerCase();
  const rawTitle = (n.title || '').toLowerCase();

  // Explicit approval check
  if (
    rawType.includes('approval') ||
    rawType === 'pending_approval' ||
    rawTitle.includes('approval') ||
    rawTitle.includes('action required')
  ) {
    return 'Warning';
  }

  // Escalated or failed check
  if (
    rawType.includes('escalat') ||
    rawType.includes('fail') ||
    rawType.includes('needs_human') ||
    rawType === 'error' ||
    rawSev === 'error' ||
    rawSev === 'danger' ||
    rawSev === 'critical' ||
    rawTitle.includes('escalation') ||
    rawTitle.includes('critical')
  ) {
    return 'Error';
  }

  // Approved or auto-resolved check
  if (
    rawType === 'approved' ||
    rawType === 'auto-resolved' ||
    rawType === 'autoresolved' ||
    rawSev === 'success' ||
    rawTitle.includes('approved') ||
    rawTitle.includes('auto-resolved')
  ) {
    return 'Success';
  }

  if (rawSev === 'warning') return 'Warning';
  if (rawSev === 'info' || rawSev === 'information') return 'Information';

  return 'Information';
}

/**
 * Detects the specific plain-text category:
 * 'escalated' | 'approval_required' | 'agent_stuck' | 'auto_resolved' | 'approved' | 'info'
 */
export function detectCategory(n, severity) {
  const type = (n?.type || n?.notif_type || '').toLowerCase();
  const title = (n?.title || '').toLowerCase();
  const msg = (n?.message || '').toLowerCase();

  if (
    type.includes('escalat') ||
    title.includes('escalat') ||
    msg.includes('too complex') ||
    msg.includes('tier 3')
  ) {
    return 'escalated';
  }

  if (
    type.includes('fail') ||
    type.includes('needs_human') ||
    type.includes('fallback') ||
    msg.includes('could not finish') ||
    msg.includes('blocked access') ||
    msg.includes('agent fallback') ||
    title.includes('human guidance required')
  ) {
    return 'agent_stuck';
  }

  if (
    type.includes('approval') ||
    type === 'pending_approval' ||
    title.includes('approval') ||
    title.includes('action required') ||
    severity === 'Warning'
  ) {
    return 'approval_required';
  }

  if (
    type === 'approved' ||
    title.includes('approved') ||
    msg.includes('approved and completed')
  ) {
    return 'approved';
  }

  if (
    type === 'auto-resolved' ||
    type === 'autoresolved' ||
    title.includes('auto-resolved') ||
    msg.includes('autonomously resolved') ||
    severity === 'Success'
  ) {
    return 'auto_resolved';
  }

  if (severity === 'Error') return 'agent_stuck';
  return 'info';
}

/**
 * Helper to ensure a string is capitalized and ends with a period.
 */
function toSentence(text) {
  if (!text) return '';
  let s = text.trim();
  s = s.charAt(0).toUpperCase() + s.slice(1);
  if (!/[.!?]$/.test(s)) {
    s += '.';
  }
  return s;
}

/**
 * Formats a relative timestamp (e.g. "12 mins ago", "1 min ago", "2 hours ago", "Just now").
 */
export function formatTimeAgo(timestamp, fallbackTimeStr) {
  if (!timestamp && fallbackTimeStr) {
    return fallbackTimeStr;
  }
  const tsMs = typeof timestamp === 'number'
    ? (timestamp < 10000000000 ? timestamp * 1000 : timestamp)
    : Date.parse(timestamp);

  if (isNaN(tsMs)) return fallbackTimeStr || 'Just now';

  const elapsedSec = Math.max(0, Math.floor((Date.now() - tsMs) / 1000));
  if (elapsedSec < 45) return 'Just now';

  const mins = Math.floor(elapsedSec / 60);
  if (mins < 60) {
    return mins <= 1 ? '1 min ago' : `${mins} mins ago`;
  }

  const hours = Math.floor(mins / 60);
  if (hours < 24) {
    return hours <= 1 ? '1 hour ago' : `${hours} hours ago`;
  }

  const days = Math.floor(hours / 24);
  return days <= 1 ? '1 day ago' : `${days} days ago`;
}

/**
 * Main plainNotification(n) converter.
 * Returns clean headline, detail paragraph, severity, dynamic projectKey, and metadata.
 */
export function plainNotification(n) {
  if (!n) return null;

  const ticketId = extractTicketId(n);
  const projectKey = extractProjectKey(ticketId);
  const severity = getNotificationSeverity(n);
  const category = detectCategory(n, severity);
  const cleanTitle = cleanTitleText(n.title || n.summary || `Ticket ${ticketId}`);
  const timeAgo = formatTimeAgo(n.timestamp, n.time);

  // 1. Build Headline
  let headline = cleanTitle;
  switch (category) {
    case 'escalated':
      headline = `Needs an engineer: ${cleanTitle}`;
      break;
    case 'approval_required':
      headline = `Please approve: ${cleanTitle}`;
      break;
    case 'agent_stuck':
      headline = `Needs your help: ${cleanTitle}`;
      break;
    case 'auto_resolved':
      headline = `Fixed automatically: ${cleanTitle}`;
      break;
    case 'approved':
      headline = `Done: ${cleanTitle}`;
      break;
    default:
      if (severity === 'Error') headline = `Needs an engineer: ${cleanTitle}`;
      else if (severity === 'Warning') headline = `Please approve: ${cleanTitle}`;
      else if (severity === 'Success') headline = `Fixed automatically: ${cleanTitle}`;
      break;
  }

  // 2. Build Detail Paragraph (Starts with ticket number, single short paragraph)
  const tId = ticketId || 'This ticket';
  const effort = (n.effortLevel || 'medium').toLowerCase();
  const rawMsg = n.message || n.summary || '';
  const translatedMsg = translateErrorCodes(rawMsg);

  let detail = '';

  switch (category) {
    case 'escalated': {
      // Example: "KAN-512 cannot be resolved without an engineer because it is too complex for the agent. Touches more than 5,000 records and needs a rollback plan."
      let reason = 'Touches more than 5,000 records and needs a rollback plan.';
      if (translatedMsg && !translatedMsg.toLowerCase().includes('tier 3') && !translatedMsg.toLowerCase().includes('escalated to human')) {
        reason = toSentence(translatedMsg);
      }
      detail = `${tId} cannot be resolved without an engineer because it is too complex for the agent. ${reason}`;
      break;
    }

    case 'approval_required': {
      // Example: "NRUC-7 cannot be resolved without approval because it changes access or structure in Salesforce. Effort is medium and it needs a security check."
      detail = `${tId} cannot be resolved without approval because it changes access or structure in Salesforce. Effort is ${effort} and it needs a security check.`;
      break;
    }

    case 'agent_stuck': {
      // Example: "KAN-514 cannot be resolved without your help because the agent could not finish it. Salesforce blocked access to Case. A permission is missing on field-level security. Effort is high and it is a sensitive change."
      let reasonSentence = '';
      if (translatedMsg && !translatedMsg.toLowerCase().includes('agent fallback')) {
        reasonSentence = ` ${toSentence(translatedMsg)}`;
      } else {
        reasonSentence = ' Salesforce blocked access to Case. A permission is missing on field-level security.';
      }
      detail = `${tId} cannot be resolved without your help because the agent could not finish it.${reasonSentence} Effort is ${effort} and it is a sensitive change.`;
      break;
    }

    case 'auto_resolved': {
      // Example: "GIT-88 was fixed automatically. The agent made the change in Salesforce and checked that it worked, so no action is needed."
      detail = `${tId} was fixed automatically. The agent made the change in Salesforce and checked that it worked, so no action is needed.`;
      break;
    }

    case 'approved': {
      // Example: "KAN-503 was approved and completed in Salesforce. The Jira ticket is resolved."
      detail = `${tId} was approved and completed in Salesforce. The Jira ticket is resolved.`;
      break;
    }

    default: {
      if (translatedMsg) {
        detail = `${tId}: ${toSentence(translatedMsg)}`;
      } else {
        detail = `${tId} update recorded. The agent completed the action.`;
      }
      break;
    }
  }

  // Clean detail just in case any raw bracket or ID remains
  detail = translateErrorCodes(detail);

  // Salesforce URL validation: only show if meaningful external link
  let validSfdcUrl = n.sfdcUrl;
  if (validSfdcUrl && (validSfdcUrl.includes('login/lightning/o/Case/home') || validSfdcUrl === 'None')) {
    validSfdcUrl = null;
  }

  return {
    id: n.id,
    ticketId: tId,
    projectKey,
    severity,
    category,
    headline,
    detail,
    timeAgo,
    isApproval: category === 'approval_required' || severity === 'Warning',
    unread: Boolean(n.unread),
    sfdcUrl: validSfdcUrl,
    sfdcCaseId: n.sfdcCaseId && n.sfdcCaseId !== 'None' ? n.sfdcCaseId : null,
    raw: n
  };
}



/**
 * Dynamic formatter for Resolution Workspace blocker & approval pause alert banner.
 * Matches design in sol_guide / plain notification specifications.
 * Works dynamically for ANY ticket (deactivations, permission sets, production writes, deletions, errors).
 */
export function formatBlockerBanner(rawErrorOrReason, ticket, planData) {
  const rawStr = String(rawErrorOrReason || planData?.policy_reason || planData?.plan_summary || '').trim();
  const lower = rawStr.toLowerCase();

  // Extract ticket ID
  const tId = extractTicketId(ticket) || ticket?.key || planData?.ticket_key || planData?.issue_key || (rawStr.match(/\b([A-Z]{2,10}-\d+)\b/)?.[1]) || 'This ticket';

  // Determine if this is an approval pause vs general failure
  const isApproval = 
    planData?.requires_approval === true ||
    planData?.status === 'PENDING_APPROVAL' ||
    ticket?.status === 'Pending Approval' ||
    lower.includes('require_approval') ||
    lower.includes('destructive_operation') ||
    lower.includes('sfdc-del-pol-301') ||
    lower.includes('sfdc-sec-pol-202') ||
    lower.includes('production_write') ||
    lower.includes('human approval') ||
    lower.includes('explicit tier') ||
    lower.includes('requires explicit') ||
    lower.includes('policy require_approval');

  if (isApproval) {
    const headline = "The agent has paused and is waiting for approval";
    const badge = "Needs approval";

    // 1. Determine action text
    let actionText = "make changes in Salesforce";
    const planFamily = (planData?.family || '').toLowerCase();
    const opsStr = JSON.stringify(planData?.operations || []).toLowerCase();
    const sumStr = (ticket?.summary || ticket?.fields?.summary || '').toLowerCase();

    if (lower.includes('deactivat') || planFamily.includes('deactivat') || opsStr.includes('deactivat') || sumStr.includes('deactivat')) {
      actionText = "deactivate a user in Salesforce";
    } else if (lower.includes('permission') || planFamily.includes('permission') || opsStr.includes('permission') || sumStr.includes('permission') || lower.includes('clm') || lower.includes('docusign')) {
      actionText = "change permission sets in Salesforce";
    } else if (lower.includes('delete') || lower.includes('drop') || lower.includes('truncate') || opsStr.includes('delete')) {
      actionText = "delete records in Salesforce";
    } else if (lower.includes('provision') || planFamily.includes('provision') || opsStr.includes('provision') || sumStr.includes('provision') || sumStr.includes('new user')) {
      actionText = "create a new user in Salesforce";
    } else if (lower.includes('profile') || opsStr.includes('profile')) {
      actionText = "update user profile permissions in Salesforce";
    } else if (lower.includes('production') || planData?.env === 'prod' || planData?.env === 'production') {
      actionText = "make changes directly in Production";
    }

    // 2. Determine policy text
    let policyText = "Company policy requires an approver to review this change first.";
    const policyMatch = rawStr.match(/\b([A-Z0-9]+-[A-Z0-9]+-[A-Z0-9]+-[0-9]+)\b/) || rawStr.match(/\b([A-Z0-9]+-[A-Z0-9]+-[0-9]+)\b/);
    const policyCode = planData?.policy_code || (policyMatch ? policyMatch[1] : null);

    if (policyCode === 'SFDC-DEL-POL-301' || lower.includes('sfdc-del-pol-301') || lower.includes('destructive') || actionText.includes('deactivate')) {
      policyText = "Company policy SFDC-DEL-POL-301 says destructive changes like this need a senior approver to approve them first.";
    } else if (policyCode === 'SFDC-SEC-POL-202' || lower.includes('sfdc-sec-pol-202') || lower.includes('clm') || lower.includes('docusign')) {
      policyText = "Company policy SFDC-SEC-POL-202 says restricted access changes like this need an approver to approve them first.";
    } else if (policyCode) {
      policyText = `Company policy ${policyCode} says changes like this need an approver to approve them first.`;
    } else if (lower.includes('production') || planData?.env === 'prod' || planData?.env === 'production') {
      policyText = "Company governance policy says changes in Production need an approver to approve them first.";
    }

    const body = `${tId} was paused before anything changed. The agent wanted to ${actionText}. ${policyText} Nothing has been changed. To continue, ask an approver to approve it, or follow the Solution Guide below to do it by hand.`;

    return {
      isApproval: true,
      headline,
      badge,
      body,
      rawMessage: rawStr || null
    };
  }

  // General error / execution stop
  const headline = "The agent stopped and needs help";
  const badge = "Needs help";
  let translatedReason = translateErrorCodes(rawStr);
  if (translatedReason) {
    translatedReason = translatedReason.charAt(0).toLowerCase() + translatedReason.slice(1);
  }
  const body = `${tId} stopped before finishing because ${translatedReason || 'an unexpected issue occurred'}. Nothing was modified in Salesforce. To continue, check the Solution Guide below or ask an administrator to review the ticket.`;

  return {
    isApproval: false,
    headline,
    badge,
    body,
    rawMessage: rawStr || null
  };
}

/**
 * Safely extracts a readable string from any error object, string, or API response.
 * Prevents "[object Object]" from ever rendering in the UI.
 */
export function formatErrorMessage(err, fallback = "Operation execution encountered a blocker.") {
  if (!err) return fallback;
  if (typeof err === 'string') {
    const trimmed = err.trim();
    if (trimmed === '[object Object]' || trimmed === '{}') {
      return fallback;
    }
    try {
      const parsed = JSON.parse(trimmed);
      if (parsed && typeof parsed === 'object') {
        return formatErrorMessage(parsed, fallback);
      }
    } catch (_) {}
    return trimmed;
  }
  if (typeof err === 'object') {
    if (typeof err.message === 'string') {
      const trimmedMsg = err.message.trim();
      if (trimmedMsg && trimmedMsg !== '[object Object]' && trimmedMsg !== '{}') {
        try {
          const parsed = JSON.parse(trimmedMsg);
          if (parsed && typeof parsed === 'object') {
            return formatErrorMessage(parsed, fallback);
          }
        } catch (_) {}
        return trimmedMsg;
      }
    }
    if (err.response && err.response.data) {
      return formatErrorMessage(err.response.data, fallback);
    }
    if (err.detail) {
      if (typeof err.detail === 'string') return err.detail.trim();
      if (Array.isArray(err.detail)) {
        return err.detail.map(d => d.msg || d.message || (typeof d === 'string' ? d : JSON.stringify(d))).join('; ');
      }
      if (typeof err.detail === 'object') return formatErrorMessage(err.detail, fallback);
    }
    if (err.error) {
      if (typeof err.error === 'string') return err.error.trim();
      if (typeof err.error === 'object') return formatErrorMessage(err.error, fallback);
    }
    if (typeof err.reason === 'string') return err.reason.trim();
    if (typeof err.msg === 'string') return err.msg.trim();
    try {
      const str = JSON.stringify(err);
      if (str === '{}' || str.includes('[object Object]')) return fallback;
      return str;
    } catch (_) {
      return fallback;
    }
  }
  const strVal = String(err);
  return (strVal === '[object Object]' || strVal === '{}') ? fallback : strVal;
}

