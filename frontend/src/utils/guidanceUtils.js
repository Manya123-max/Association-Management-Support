/**
 * guidanceUtils.js
 * Plain-language transformation engine for ticket resolution guidance.
 * Converts technical playbooks, tiers, and telemetry into accessible help-centre content.
 *
 * Rules:
 * - No raw role names (salesforce_admin)
 * - No raw tool names (jira_get_issue)
 * - No "Tier", no "IQR", no "n=", no percentages visible outside "For engineers"
 * - Plain time: "About 20 seconds", "About 5 days"
 * - If sample_size < 20: "Not enough history yet"
 * - If 0 similar tickets: "We have not seen a ticket exactly like this before, so this is our standard way of handling new requests."
 * - Wait time note says "includes waiting time"
 */

/**
 * Maps raw backend role identifiers to human-friendly titles.
 */
export function formatRoleName(role) {
  if (!role) return 'A Salesforce administrator';
  const r = role.toLowerCase().trim();
  if (r.includes('admin') || r === 'salesforce_admin') return 'A Salesforce administrator';
  if (r.includes('architect') || r === 'salesforce_architect') return 'A Salesforce architect';
  if (r.includes('security') || r === 'security_lead') return 'A Security lead';
  if (r.includes('lead') || r === 'team_lead') return 'A Team lead';
  if (r.includes('manager')) return 'A Support manager';
  return 'A designated approver';
}

/**
 * Maps seconds into natural speech: "About 20 seconds", "About 1 minute".
 */
export function formatAgentTime(seconds) {
  if (!seconds || isNaN(seconds)) return 'About 20 seconds';
  const sec = Math.round(seconds);
  if (sec < 45) return `About ${Math.max(15, Math.round(sec / 5) * 5)} seconds`;
  if (sec < 90) return 'About 1 minute';
  const mins = Math.round(sec / 60);
  return `About ${mins} minutes`;
}

/**
 * Maps days into natural speech: "About 5 days".
 */
export function formatHumanDays(days) {
  if (days == null || isNaN(days)) return 'About 5 days';
  const d = Math.round(days);
  if (d <= 1) return 'About 1 day';
  return `About ${d} days`;
}

/**
 * Parses and translates a raw technical step into a plain title and description.
 */
export function translateStep(stepStr, index, ticketContext = {}) {
  if (!stepStr) return { title: `Step ${index + 1}`, description: '' };

  // Remove leading numbers e.g. "1. "
  const raw = stepStr.replace(/^\d+[\.\)]\s*/, '').trim();
  const lower = raw.toLowerCase();

  // Try extracting person / entity name from ticket if present
  const personName = ticketContext?.requester || ticketContext?.first_name 
    ? `${ticketContext.first_name || ''} ${ticketContext.last_name || ''}`.trim()
    : (ticketContext?.summary?.match(/for\s+([A-Z][a-z]+\s+[A-Z][a-z]+)/i)?.[1] || '');

  // 1. Triage / Lookup / Identification
  if (lower.includes('look up target user') || lower.includes('initial triage') || lower.includes('verify ticket requester')) {
    return {
      title: 'Check who asked',
      description: 'The agent confirms the request comes from someone on this project.'
    };
  }

  // 2. Access / Record Inspection
  if (lower.includes('current access') || lower.includes('inspect target') || lower.includes('describe') || lower.includes('query')) {
    const targetDesc = personName ? `${personName} already has.` : 'the user or record currently has.';
    return {
      title: 'Look at the current access',
      description: `It checks what Salesforce access ${targetDesc}`
    };
  }

  // 3. Security / Policy check
  if (lower.includes('policy') || lower.includes('restricted') || lower.includes('elevated') || lower.includes('rate limit')) {
    return {
      title: 'Check safety and permission rules',
      description: 'The agent verifies the change against company security rules before proceeding.'
    };
  }

  // 4. Staging / Approval Gate
  if (lower.includes('approval') || lower.includes('proposed') || lower.includes('modal') || lower.includes('await lead review')) {
    return {
      title: 'Prepare the change and wait for approval',
      description: 'It writes down the exact change it wants to make. Nothing changes until someone approves.'
    };
  }

  // 5. Execution & Reporting
  if (lower.includes('insert') || lower.includes('deploy') || lower.includes('apply') || lower.includes('update jira') || lower.includes('rest api')) {
    return {
      title: 'Make the change and report back',
      description: 'After approval, the agent applies it and adds a note to the Jira ticket.'
    };
  }

  // Generic fallback: Split on first period or clause
  const parts = raw.split(/[:\.]\s+/);
  if (parts.length > 1) {
    return {
      title: parts[0].trim(),
      description: parts.slice(1).join('. ').trim()
    };
  }

  return {
    title: `Step ${index + 1}`,
    description: raw
  };
}

/**
 * Groups tools by system and determines plain description and action badge.
 */
export function summarizeSystemsUsed(toolsRequired = [], isApprovalRequired = false, ticketContext = {}) {
  const systems = [];
  const toolList = Array.isArray(toolsRequired) ? toolsRequired : [];

  const hasJira = toolList.some(t => (t.name || '').toLowerCase().includes('jira'));
  const sfdcTools = toolList.filter(t => (t.name || '').toLowerCase().includes('salesforce') || (t.name || '').toLowerCase().includes('ops_'));

  const sfdcHasRead = sfdcTools.some(t => t.mode === 'read' || (t.name || '').includes('query') || (t.name || '').includes('get'));
  const sfdcHasWrite = sfdcTools.some(t => t.mode === 'write' || (t.name || '').includes('assign') || (t.name || '').includes('create') || (t.name || '').includes('provision') || (t.name || '').includes('update'));

  // Target entity / person name
  const personName = ticketContext?.requester || ticketContext?.first_name
    ? `${ticketContext.first_name || ''} ${ticketContext.last_name || ''}`.trim()
    : (ticketContext?.summary?.match(/for\s+([A-Z][a-z]+\s+[A-Z][a-z]+)/i)?.[1] || '');

  // 1. Jira system line
  if (hasJira || toolList.length === 0) {
    systems.push({
      system: 'Jira',
      description: 'reads this ticket, and adds a note when finished.',
      actionText: 'Makes a small change',
      actionType: 'warning' // orange
    });
  }

  // 2. Salesforce Read
  if (sfdcHasRead || (!sfdcHasRead && !sfdcHasWrite)) {
    systems.push({
      system: 'Salesforce',
      description: 'looks at current access.',
      actionText: 'Read only',
      actionType: 'safe' // green
    });
  }

  // 3. Salesforce Write
  if (sfdcHasWrite) {
    const actionDesc = personName
      ? `gives ${personName} the new access.`
      : 'applies the requested change.';
    
    systems.push({
      system: 'Salesforce',
      description: actionDesc,
      actionText: isApprovalRequired ? 'Makes a change, needs approval.' : 'Makes a change',
      actionType: 'warning' // orange
    });
  }

  return systems;
}

/**
 * Normalises raw guidance response and ticket context into the clean Help Centre model.
 */
export function normaliseGuidance(guidance, ticket = {}) {
  if (!guidance) return null;

  const rawPlaybook = guidance.playbook || {};
  const timing = guidance.timing_estimation || {};
  const agentEst = timing.agent_execution_estimate || {};
  const humanEst = timing.human_turnaround_historical || {};
  const approverRoles = guidance.approver_roles || rawPlaybook.approver_roles || [];
  const similarTickets = guidance.similar_tickets || [];

  const tierStr = String(guidance.governance_tier || rawPlaybook.risk_tier || 'Tier 2');
  const isApprovalRequired = tierStr.includes('2') || tierStr.includes('3') || approverRoles.length > 0;

  const sampleSize = humanEst.sample_size || (similarTickets.length > 0 ? similarTickets.length : 0);
  const reviewedDate = rawPlaybook.reviewed_at ? formatDateString(rawPlaybook.reviewed_at) : 'recently';
  const primaryRole = formatRoleName(approverRoles[0]);

  // 1. Dynamic Subtitle
  let subtitle = '';
  if (sampleSize >= 20) {
    subtitle = `Based on ${sampleSize} similar tickets we have handled before. Last checked by ${primaryRole.toLowerCase()} on ${reviewedDate}.`;
  } else if (sampleSize > 0) {
    subtitle = `Based on past tickets we have handled before. Last checked by ${primaryRole.toLowerCase()} on ${reviewedDate}.`;
  } else {
    subtitle = 'We have not seen a ticket exactly like this before, so this is our standard way of handling new requests.';
  }

  // 2. Dynamic Yellow Callout Note
  let calloutNote = '';
  const taskCategory = (guidance.task_category || rawPlaybook.task_category || ticket.task_category || '').toLowerCase();
  
  if (isApprovalRequired) {
    if (taskCategory.includes('access') || taskCategory.includes('security') || taskCategory.includes('permission')) {
      calloutNote = `This request changes who can see information in Salesforce, so the agent will not do it on its own. ${primaryRole} needs to approve it first.`;
    } else if (taskCategory.includes('schema') || taskCategory.includes('field') || taskCategory.includes('object')) {
      calloutNote = `This request creates or modifies structure in Salesforce, so the agent will not do it on its own. ${primaryRole} needs to approve it first.`;
    } else if (taskCategory.includes('bulk') || taskCategory.includes('cycle') || taskCategory.includes('data')) {
      calloutNote = `This request imports bulk records into Salesforce, so the agent will not do it on its own. ${primaryRole} needs to approve it first.`;
    } else {
      calloutNote = `This request makes state changes in Salesforce, so the agent will not do it on its own. ${primaryRole} needs to approve it first.`;
    }
  } else {
    calloutNote = 'This request follows an automated procedure that the agent can complete safely on its own. No human approval is needed.';
  }

  // 3. Dynamic Steps
  const rawSteps = guidance.steps && guidance.steps.length > 0
    ? guidance.steps
    : (rawPlaybook.standard_steps && rawPlaybook.standard_steps.length > 0 ? rawPlaybook.standard_steps : []);

  const steps = rawSteps.map((s, idx) => translateStep(s, idx, ticket));

  // 4. Three Columns ("What you need to know")
  const approverValue = isApprovalRequired ? primaryRole : 'No one';
  const approverSub = isApprovalRequired ? 'Anyone with that role on this project' : 'The agent executes this autonomously';

  const agentTimeValue = formatAgentTime(agentEst.median_seconds);
  const agentTimeSub = isApprovalRequired ? 'Once it has been approved' : 'From start to finish';

  let humanTimeValue = '';
  let humanTimeSub = '';
  if (sampleSize < 20) {
    humanTimeValue = 'Not enough history yet';
    humanTimeSub = 'Fewer than 20 past tickets are recorded for this category.';
  } else {
    const medDays = humanEst.median_days != null ? humanEst.median_days : 5;
    humanTimeValue = formatHumanDays(medDays);
    const p25 = Math.round(humanEst.iqr_25th_percentile_days || 2);
    const p75 = Math.round(humanEst.iqr_75th_percentile_days || 15);
    humanTimeSub = `Most take ${p25} to ${p75} days, based on ${sampleSize} past tickets. This includes waiting time.`;
  }

  // 5. Systems Used
  const systems = summarizeSystemsUsed(guidance.tools_required || rawPlaybook.required_tools, isApprovalRequired, ticket);

  // 6. Raw Technical Data (For Engineers Section)
  const rawTechnical = {
    playbookId: rawPlaybook.playbook_id || 'GENERAL-FALLBACK',
    version: rawPlaybook.version || '1.0.0',
    governanceTier: guidance.governance_tier || (isApprovalRequired ? 'Tier 2' : 'Tier 1'),
    approverRoles: approverRoles.length > 0 ? approverRoles : ['None (Autonomous)'],
    tools: (guidance.tools_required || rawPlaybook.required_tools || []).map(t => typeof t === 'string' ? t : t.name),
    sampleSize: sampleSize,
    medianTurnaroundDays: humanEst.median_days,
    iqr25: humanEst.iqr_25th_percentile_days,
    iqr75: humanEst.iqr_75th_percentile_days,
    confidence: guidance.confidence_score ? `${Math.round(guidance.confidence_score * 100)}%` : 'Standard'
  };

  return {
    subtitle,
    calloutNote,
    steps,
    approver: {
      value: approverValue,
      sub: approverSub
    },
    agentTime: {
      value: agentTimeValue,
      sub: agentTimeSub
    },
    humanTime: {
      value: humanTimeValue,
      sub: humanTimeSub
    },
    systems,
    similarTickets,
    rawTechnical,
    isApprovalRequired
  };
}

function formatDateString(dateStr) {
  try {
    const d = new Date(dateStr);
    if (isNaN(d.getTime())) return dateStr;
    return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  } catch (_) {
    return dateStr;
  }
}

