import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useTickets } from '../hooks/useTickets';
import { apiService, formatSalesforceUrl } from '../services/apiService';
import { ApprovalWarningModal } from '../components/ApprovalWarningModal';
import { ResolutionGuidanceCard } from '../components/guidance/ResolutionGuidanceCard';
import { PasswordResetModal } from '../components/PasswordResetModal';
import { CodeEngineeringSection } from '../components/CodeEngineeringSection';
import { ImplementationReviewCard } from '../components/workspace/ImplementationReviewCard';
import { formatErrorMessage, formatBlockerBanner } from '../utils/notificationUtils';

export function ResolutionWorkspacePage() {
  const navigate = useNavigate();
  const { ticketId, id } = useParams();
  // Get the ticket ID from URL params — normalize spaces to hyphens and upper case
  const rawId = decodeURIComponent(ticketId || id || '').trim();
  const targetId = rawId.replace(/\s+/g, '-').toUpperCase();
  const { tickets, loading: ticketsLoading, refreshTickets } = useTickets();

  const [fetchedTicket, setFetchedTicket] = useState(null);
  const [fetchError, setFetchError] = useState(false);
  const [isExecuting, setIsExecuting] = useState(false);
  const [activeAgentStep, setActiveAgentStep] = useState(0);
  const [liveRun, setLiveRun] = useState(null);
  const [planData, setPlanData] = useState(null);
  const [isRejecting, setIsRejecting] = useState(false);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [executionError, setExecutionError] = useState(null);
  const [showTechDetails, setShowTechDetails] = useState(false);
  const [isDismissedBanner, setIsDismissedBanner] = useState(false);
  const [isResetting, setIsResetting] = useState(false);
  const [guidanceData, setGuidanceData] = useState(null);
  const [guidanceLoading, setGuidanceLoading] = useState(false);
  const [isGuidanceOpen, setIsGuidanceOpen] = useState(false);
  const [isPasswordModalOpen, setIsPasswordModalOpen] = useState(false);
  const [passwordResetError, setPasswordResetError] = useState(null);

  // Phase 7: Code Engineering & Repository Execution State
  const [codeTask, setCodeTask] = useState(null);
  const [prStatus, setPrStatus] = useState(null);
  const [isInvestigatingCode, setIsInvestigatingCode] = useState(false);
  const [isApprovingCode, setIsApprovingCode] = useState(false);
  const [isExecutingCode, setIsExecutingCode] = useState(false);
  const [isPublishingPr, setIsPublishingPr] = useState(false);
  const [currentEngineeringPlan, setCurrentEngineeringPlan] = useState(null);

  const refreshWorkspaceData = useCallback(async (force = true) => {
    if (!targetId) return;
    try {
      const [liveTicket, plan, run, codeTaskRes] = await Promise.all([
        apiService.getTicketById(targetId, force).catch(() => null),
        apiService.getTicketPlan(targetId).catch(() => null),
        apiService.getAgentRunForTicket(targetId).catch(() => null),
        apiService.getCodeTaskForTicket(targetId).catch(() => null)
      ]);

      if (liveTicket) {
        setFetchedTicket(liveTicket);
        setFetchError(false);
      } else if (!ticketsLoading) {
        setFetchError(true);
      }

      if (plan && plan.plan_exists !== false && plan.status !== 'NO_PLAN') setPlanData(plan);
      else setPlanData(null);


      if (run && run.found) setLiveRun(run);
      else setLiveRun(null);

      if (codeTaskRes && codeTaskRes.has_task) {
        setCodeTask(codeTaskRes);
        if (codeTaskRes.task_id && codeTaskRes.pr_number) {
          apiService.getCodeTaskPrStatus(codeTaskRes.task_id)
            .then(res => setPrStatus(res))
            .catch(() => null);
        }
      } else {
        setCodeTask(null);
        setPrStatus(null);
      }
    } catch (e) {
      console.error("Error refreshing workspace data:", e);
    }
  }, [targetId, ticketsLoading]);

  // Reset on-demand guidance state when switching tickets
  useEffect(() => {
    setGuidanceData(null);
    setIsGuidanceOpen(false);
    setGuidanceLoading(false);
    refreshWorkspaceData(false);
  }, [targetId, refreshWorkspaceData]);

  const ticket = fetchedTicket || (tickets && tickets.find(t => (t?.id && String(t.id).toUpperCase() === targetId) || (t?.key && String(t.key).toUpperCase() === targetId)));

  const titleLower = String(ticket?.title || "").toLowerCase();
  const summaryLower = String(ticket?.summary || "").toLowerCase();
  const combinedText = `${titleLower} ${summaryLower}`;
  const ticketFullText = `${ticket?.title || ''} ${ticket?.summary || ''} ${ticket?.id || ''} ${ticket?.description || ''}`.toLowerCase();

  // Phase 7: Cluster 6 Code Engineering Task Detection
  const isCodeEngineeringTicket = Boolean(
    codeTask?.has_task ||
    ticket?.cluster === 6 ||
    ['repo_software_bug_fix', 'repo_feature_development'].includes(ticket?.subtype) ||
    combinedText.includes('repository') ||
    combinedText.includes('git repo') ||
    combinedText.includes('pull request') ||
    (ticketFullText.includes('code') && (ticketFullText.includes('fix') || ticketFullText.includes('repo')))
  );

  // On-demand guidance retrieval handler
  const handleToggleGuidance = useCallback(async () => {
    if (isGuidanceOpen) {
      setIsGuidanceOpen(false);
      return;
    }

    setIsGuidanceOpen(true);
    if (guidanceData) return;

    setGuidanceLoading(true);
    try {
      let data;
      if (isCodeEngineeringTicket) {
        const [manualData, ticketGuidance] = await Promise.all([
          apiService.getManualGuide(targetId),
          apiService.getTicketGuidance(targetId)
        ]);
        if (manualData) {
          data = manualData.apex_diagnosis || !ticketGuidance?.apex_diagnosis
            ? manualData
            : { ...manualData, apex_diagnosis: ticketGuidance.apex_diagnosis };
        } else {
          data = ticketGuidance;
        }
      } else {
        data = await apiService.getManualGuide(targetId) || await apiService.getTicketGuidance(targetId);
      }
      setGuidanceData(data);
    } catch (err) {
      console.error("Failed to retrieve guidance on demand:", err);
    } finally {
      setGuidanceLoading(false);
    }
  }, [isGuidanceOpen, guidanceData, targetId, isCodeEngineeringTicket]);

  // Subscribe to Real-Time SSE Events for target ticket
  useEffect(() => {
    if (!targetId) return;
    const unsubscribe = apiService.subscribeToEvents((event) => {
      const evTicketId = (event.data?.ticket_id || event.data?.issue_key || event.data?.id || '').toUpperCase();
      if (['ticket_updated', 'plan_staged', 'run_completed', 'ticket_created'].includes(event.type)) {
        if (!evTicketId || evTicketId === targetId.toUpperCase()) {
          refreshWorkspaceData(true);
          refreshTickets(true);
        }
      }
    });
    return () => unsubscribe();
  }, [targetId, refreshWorkspaceData, refreshTickets]);

  // Redirect to /tickets if no ticket ID in URL
  useEffect(() => {
    if (!targetId) {
      navigate('/tickets', { replace: true });
    }
  }, [targetId, navigate]);

  useEffect(() => {
    setFetchError(false);
  }, [targetId]);

  // Show loading state while fetching the ticket
  if (!ticket) {
    if (fetchError) {
      return (
        <div className="flex flex-col items-center justify-center min-h-[50vh] w-full p-8 text-center space-y-4">
          <div className="w-16 h-16 rounded-full bg-error/10 text-error flex items-center justify-center">
            <span className="material-symbols-outlined text-3xl">sentiment_dissatisfied</span>
          </div>
          <div className="flex flex-col gap-1">
            <h2 className="text-xl font-bold text-on-surface">Ticket {targetId} Not Found</h2>
            <p className="text-sm text-on-surface-variant">The requested ticket key does not exist on the Jira Cloud workspace or could not be loaded.</p>
          </div>
          <button
            onClick={() => navigate('/tickets')}
            className="px-4 py-2 rounded-lg bg-primary text-on-primary text-xs font-bold shadow-xs hover:bg-primary/90 transition-colors cursor-pointer"
          >
            Back to Tickets Queue
          </button>
        </div>
      );
    }

    return (
      <div className="flex items-center justify-center min-h-[50vh] w-full">
        <div className="flex flex-col items-center gap-4 text-on-surface-variant">
          <span className="material-symbols-outlined text-4xl animate-spin text-secondary">autorenew</span>
          <span className="text-sm font-semibold">Loading ticket {targetId}...</span>
        </div>
      </div>
    );
  }

  // Single Source of Truth for Approval and Resolution states based on plan & ticket status:
  const isJiraResolved = ['resolved', 'closed', 'done'].includes((ticket?.status || '').toLowerCase());
  const isPlanVerified = planData?.status === 'EXECUTED_VERIFIED' || planData?.status === 'RESOLVED' || liveRun?.status === 'completed';
  const isResolved = isJiraResolved || isPlanVerified || activeAgentStep >= 5;

  // Determine Dynamic Specialist Agent and Work Brief parameters based on ticket features
  const idUpper = String(ticket?.id || "").toUpperCase();
  const isPasswordResetTicket = ticketFullText.includes('password') && (ticketFullText.includes('reset') || ticketFullText.includes('unlock') || ticketFullText.includes('change') || ticketFullText.includes('pwd'));

  const isPendingApproval = !isResolved && !(isCodeEngineeringTicket && !planData) && (planData?.status === 'PENDING_APPROVAL' || ticket?.status === 'Pending Approval' || ticket?.status === 'Awaiting Approval');
  const hasBlocker = Boolean(executionError || (isPendingApproval && !isDismissedBanner));
  const bannerInfo = hasBlocker ? formatBlockerBanner(executionError || planData?.policy_reason || planData?.plan_summary, ticket, planData) : null;

  let specialistName = ticket?.specialistAgent || planData?.specialist_agent || liveRun?.specialist_agent || planData?.agent_assigned || liveRun?.agent_assigned;
  if (isCodeEngineeringTicket) {
    if (ticket?.subtype === 'salesforce_app_diagnostics') {
      specialistName = "AppFeatureAgent (Cluster 6)";
    } else {
      specialistName = "CodeEngineeringAgent (Cluster 6)";
    }
  } else if (!specialistName || typeof specialistName !== 'string') {
    const rawSteps = planData?.proposed_plan || planData?.operations || planData?.proposed_steps || [];
    const stepsArr = Array.isArray(rawSteps) ? rawSteps : [];
    const stepStr = JSON.stringify(stepsArr).toLowerCase();

    if (stepStr.includes("perm") || stepStr.includes("access") || combinedText.includes("permission set") || combinedText.includes("perm set") || combinedText.includes("user")) {
      specialistName = "IdentityAccessAgent (Cluster 1)";
    } else if (stepStr.includes("excel") || stepStr.includes("bulk") || stepStr.includes("cycle") || combinedText.includes("excel") || combinedText.includes("bulk") || combinedText.includes("cycle")) {
      specialistName = "DataLoaderAgent (Cluster 3)";
    } else if (stepStr.includes("ddl") || stepStr.includes("custom") || stepStr.includes("field") || combinedText.includes("custom object") || combinedText.includes("field")) {
      specialistName = "SchemaAdminAgent (Cluster 2)";
    } else if (combinedText.includes("cert") || combinedText.includes("sso") || combinedText.includes("saml")) {
      specialistName = "InfraCertAgent (Cluster 4)";
    } else if (combinedText.includes("sync") || combinedText.includes("middleware") || combinedText.includes("integration")) {
      specialistName = "SfdcSyncAgent (Cluster 5)";
    } else if (combinedText.includes("defect") || combinedText.includes("bug") || combinedText.includes("payment") || combinedText.includes("failing")) {
      specialistName = "AppFeatureAgent (Cluster 6)";
    } else if (combinedText.includes("report") || combinedText.includes("dashboard") || combinedText.includes("analytics")) {
      specialistName = "ReportingAgent (Cluster 7)";
    } else {
      specialistName = "IdentityAccessAgent (Cluster 1)";
    }
  }
  specialistName = String(specialistName || 'IdentityAccessAgent');

  let step3Action = typeof planData?.plan_summary === 'string' ? planData.plan_summary : (planData?.plan_summary ? JSON.stringify(planData.plan_summary) : null);
  if (!step3Action) {
    if (Array.isArray(planData?.operations) && planData.operations.length > 0) {
      const firstOp = planData.operations[0];
      const targetEntity = typeof firstOp === 'object' ? (firstOp?.permission_set_name || firstOp?.username_or_email || firstOp?.target_user_id || 'Access Action') : 'Access Action';
      step3Action = `${firstOp?.op || 'Action'}: ${typeof targetEntity === 'object' ? JSON.stringify(targetEntity) : String(targetEntity)}`;
    } else if (Array.isArray(planData?.proposed_plan) && planData.proposed_plan.length > 0) {
      const firstStep = planData.proposed_plan[0];
      const objName = typeof firstStep === 'object' ? firstStep?.object_name : 'Record';
      step3Action = `${firstStep?.action || 'Execute'} ${typeof objName === 'object' ? JSON.stringify(objName) : String(objName || 'Record')}`;
    } else {
      step3Action = "Executes automated resolution plan";
    }
  }
  step3Action = String(step3Action || "Executes automated resolution plan");

  let step4Action = liveRun?.salesforce_id 
    ? `Verified Salesforce ID: ${typeof liveRun.salesforce_id === 'object' ? JSON.stringify(liveRun.salesforce_id) : String(liveRun.salesforce_id)}` 
    : "Syncs resolution with Salesforce & Jira";
  step4Action = String(step4Action);
  let workBriefTitle = `${specialistName} Work Brief`;
  let briefBadge = isPendingApproval ? "Approval Gated" : isResolved ? "Resolved & Verified" : "Plan Ready";
  
  let briefParams = [
    { label: "Target System", value: "Salesforce CRM & Jira Cloud" },
    { label: "Operational Priority", value: ticket?.severity || ticket?.operationalPriority || "P2" },
    { label: "Governance Evaluation", value: isPendingApproval ? "Awaiting Review" : "Policy Evaluated" }
  ];

  const stepsList = planData?.proposed_plan || planData?.operations || planData?.proposed_steps;
  if (Array.isArray(stepsList) && stepsList.length > 0) {
    briefParams = stepsList.map((s, idx) => {
      const actionLabel = s?.action || s?.op || s?.tool || `Step ${idx + 1}`;
      let targetVal = s?.object_name || s?.target_system || s?.username_or_email || s?.email || s?.permission_set_name || s?.target_user_id;
      if (!targetVal && (s?.args || s?.payload || s?.parameters)) {
        targetVal = JSON.stringify(s.args || s.payload || s.parameters);
      }
      return {
        label: `Step ${idx + 1}: ${actionLabel}`,
        value: typeof targetVal === 'object' ? JSON.stringify(targetVal) : String(targetVal || 'Execution Action')
      };
    });
  } else if (liveRun?.tool_used || liveRun?.salesforce_id) {
    briefParams = [
      { label: "Tool Executed", value: liveRun.tool_used || "Salesforce DML Action" },
      { label: "Salesforce Record ID", value: liveRun.salesforce_id || "ASSIGNMENT_COMPLETED" },
      { label: "Salesforce URL", value: liveRun.salesforce_url || "Lightning Link Active" },
      { label: "Status Check", value: liveRun.status === 'completed' ? "Verified True" : liveRun.status }
    ];
  }

  const handleApprovePlan = async () => {
    setIsExecuting(true);
    setExecutionError(null);
    setActiveAgentStep(3);

    const pollInterval = setInterval(() => {
      refreshWorkspaceData(true);
    }, 400);

    try {
      const payload = planData?.plan_hash ? { plan_hash: planData.plan_hash } : {};
      const res = await apiService.approvePlan(targetId, payload);
      clearInterval(pollInterval);

      if (res.status === 'needs_human') {
        setFetchedTicket(prev => prev ? { ...prev, status: 'Needs Human' } : null);
        setPlanData(null);
        await refreshWorkspaceData(true);
        setActiveAgentStep(4);
        setIsExecuting(false);
        if (refreshTickets) refreshTickets();
        setExecutionError(formatErrorMessage(res.error, "Execution unverified; escalated to Needs Human."));
        return;
      }

      if ((res.status !== 'success' && res.status !== 'resolved' && res.status !== 'completed') || res.verified === false) {
        throw new Error(res.error || res.message || `Approval unverified (Status: ${res.status})`);
      }

      setFetchedTicket(prev => prev ? { ...prev, status: 'Resolved' } : null);
      setPlanData(null);
      await refreshWorkspaceData(true);
      setActiveAgentStep(5);
      setIsExecuting(false);
      if (refreshTickets) refreshTickets();

      const recordId = res?.sf_id || res?.results?.sf_id || res?.results?.results?.sf_id || liveRun?.salesforce_id || ticket.sfdcCaseId;
      const rawTargetUrl = res?.url || res?.results?.url || liveRun?.salesforce_url || ticket.sfdcUrl;
      const targetUrl = formatSalesforceUrl(recordId, rawTargetUrl);
      if (targetUrl) {
        apiService.openInChrome(targetUrl);
      }
    } catch (e) {
      clearInterval(pollInterval);
      console.error("Failed to approve plan:", e);
      setExecutionError(formatErrorMessage(e, "Failed to approve plan on backend"));
      setIsExecuting(false);
    }
  };

  const handleRejectPlan = async () => {
    const reason = window.prompt("Enter reason for rejecting this resolution plan:", "High-risk DDL mutation or multi-object chain rejected by engineer") || "Rejected by L2 Engineer";
    setIsRejecting(true);
    try {
      await apiService.rejectPlan(targetId, reason);
      await refreshWorkspaceData(true);
      if (refreshTickets) refreshTickets();
    } catch (e) {
      console.error("Failed to reject plan:", e);
    } finally {
      setIsRejecting(false);
    }
  };

  const handleResetTicket = async () => {
    setIsResetting(true);
    setExecutionError(null);
    setIsDismissedBanner(false);
    try {
      await apiService.resetTicket(targetId);
      setActiveAgentStep(0);
      setLiveRun(null);
      setPlanData(null);
      setIsExecuting(false);
      setFetchedTicket(prev => prev ? {
        ...prev,
        status: 'In Progress',
        requiresApproval: false,
        isResolvedByClaude: false,
        sfdcCaseId: '',
        sfdcUrl: ''
      } : null);
      await refreshWorkspaceData(true);
      if (refreshTickets) refreshTickets(true);
    } catch (e) {
      console.error("Failed to reset ticket:", e);
      setExecutionError(formatErrorMessage(e, "Failed to reset ticket"));
    } finally {
      setIsResetting(false);
    }
  };

  const handlePasswordResetSubmit = async (payload) => {
    setIsExecuting(true);
    setPasswordResetError(null);
    setActiveAgentStep(3);

    try {
      const res = await apiService.resetTicketPassword(targetId, payload);
      if (res && res.status === 'resolved') {
        setIsPasswordModalOpen(false);
        setActiveAgentStep(5);
        setFetchedTicket(prev => prev ? { ...prev, status: 'Resolved', isResolvedByClaude: true } : null);
        setLiveRun({
          run_id: `run_${targetId.toLowerCase()}`,
          status: 'completed',
          tool_used: 'ops_reset_password',
          salesforce_id: res.salesforce_id,
          salesforce_url: res.salesforce_url,
          steps: [
            { step: 'Ingest ticket', detail: `Password reset verified for ${payload.username_or_email}`, status: 'completed' },
            { step: 'Policy evaluation', detail: 'SFDC-SEC-POL-101 complexity satisfied', status: 'completed' },
            { step: 'Password configuration', detail: 'Operator temporary password configured', status: 'completed' },
            { step: 'Salesforce mutation', detail: `User password updated on Salesforce`, status: 'completed' },
            { step: 'Jira synchronization', detail: 'Resolution note posted & ticket closed', status: 'completed' }
          ]
        });
        await refreshWorkspaceData(true);
        if (refreshTickets) refreshTickets(true);
      } else {
        throw new Error(res?.error || 'Failed to apply password reset in Salesforce.');
      }
    } catch (err) {
      console.error("Password reset execution failed:", err);
      setPasswordResetError(err.message || 'Operation failed.');
    } finally {
      setIsExecuting(false);
    }
  };

  // Phase 7: Code Engineering Action Handlers
  const handleInvestigateCode = async () => {
    setIsInvestigatingCode(true);
    setExecutionError(null);
    try {
      const projectKey = targetId.includes('-') ? targetId.split('-')[0] : (ticket?.projectKey || ticket?.project_key || '');
      await apiService.stageCodeExecutionPlan({
        ticket_id: targetId,
        jira_project_key: projectKey,
        ticket_summary: ticket?.summary || ticket?.title || '',
        ticket_description: ticket?.description || ''
      });
      await refreshWorkspaceData(true);
      if (refreshTickets) refreshTickets();
    } catch (err) {
      console.error("Failed to start code investigation:", err);
      setExecutionError(formatErrorMessage(err, "Failed to start code engineering investigation"));
    } finally {
      setIsInvestigatingCode(false);
    }
  };

  const handleApproveCodePlan = async () => {
    if (!codeTask?.plan_hash) return;
    setIsApprovingCode(true);
    setExecutionError(null);
    try {
      await apiService.approveCodeExecutionPlan({
        issue_key: targetId,
        plan_hash: codeTask.plan_hash,
        reviewer_id: 'user',
        reviewer_email: 'reviewer@ams.internal'
      });
      await refreshWorkspaceData(true);
      if (refreshTickets) refreshTickets();
    } catch (err) {
      console.error("Failed to approve code plan:", err);
      setExecutionError(formatErrorMessage(err, "Failed to approve code plan"));
    } finally {
      setIsApprovingCode(false);
    }
  };

  const handleRejectCodePlan = async (reason) => {
    try {
      await apiService.rejectPlan(targetId, reason || 'Rejected by human reviewer');
      await refreshWorkspaceData(true);
      if (refreshTickets) refreshTickets();
    } catch (err) {
      console.error("Failed to reject code plan:", err);
    }
  };

  const handleExecuteCodeSandbox = async () => {
    if (!codeTask?.task_id) return;
    setIsExecutingCode(true);
    setExecutionError(null);
    try {
      await apiService.executeCodeTask({ task_id: codeTask.task_id });
      await refreshWorkspaceData(true);
      if (refreshTickets) refreshTickets();
    } catch (err) {
      console.error("Failed to execute code in sandbox:", err);
      setExecutionError(formatErrorMessage(err, "Sandbox code execution failed"));
    } finally {
      setIsExecutingCode(false);
    }
  };

  const handlePublishPullRequest = async () => {
    if (!codeTask?.task_id) return;
    setIsPublishingPr(true);
    setExecutionError(null);
    try {
      await apiService.publishCodePullRequest({ task_id: codeTask.task_id });
      await refreshWorkspaceData(true);
      if (refreshTickets) refreshTickets();
    } catch (err) {
      console.error("Failed to publish pull request:", err);
      setExecutionError(formatErrorMessage(err, "Failed to create pull request"));
    } finally {
      setIsPublishingPr(false);
    }
  };

  const handleExecuteAgent = async () => {
    if (isPasswordResetTicket) {
      setIsPasswordModalOpen(true);
      return;
    }

    setIsExecuting(true);
    setExecutionError(null);
    setIsDismissedBanner(false);
    setActiveAgentStep(1);

    const pollInterval = setInterval(() => {
      refreshWorkspaceData(true);
    }, 400);

    try {
      const res = await apiService.processTicket(targetId);
      clearInterval(pollInterval);
      if (res.plan) {
        setPlanData(res.plan);
      }
      if (res.execution_results) {
        setLiveRun(prev => ({
          ...(prev || {}),
          status: res.status === 'resolved' ? 'completed' : res.status,
          tool_used: res.execution_results.target_object || res.execution_results.action || 'Salesforce Automation',
          salesforce_id: res.execution_results.user_id || res.execution_results.salesforce_result?.salesforce_id || res.execution_results.first_record_id,
          salesforce_url: res.execution_results.salesforce_result?.url || res.execution_results.first_record_url
        }));
      }
      if (res.status === 'resolved' || res.status === 'success') {
        setFetchedTicket(prev => prev ? { ...prev, status: 'Resolved' } : null);
        setActiveAgentStep(5);
        setExecutionError(null);
      } else if (res.status === 'pending_approval' || res.status === 'requires_approval') {
        setFetchedTicket(prev => prev ? { ...prev, status: 'Pending Approval' } : null);
        setActiveAgentStep(3);
        setExecutionError(res.error || res.message || res.plan?.plan_summary || 'Plan requires human approval before execution.');
        setIsDismissedBanner(false);
      } else {
        setActiveAgentStep(3);
        const errMsg = res.error || res.message || (res.status === 'execution_failed' ? 'Execution failed during automated step.' : `Agent stopped with status: ${res.status}`);
        setExecutionError(formatErrorMessage(errMsg));
        if (res.status === 'needs_human' || res.status === 'execution_failed') {
          setFetchedTicket(prev => prev ? { ...prev, status: 'Needs Human' } : null);
        }
      }
      await refreshWorkspaceData(true);
      setIsExecuting(false);
      if (refreshTickets) refreshTickets();

      const recordId = res?.results?.sf_id || res?.sf_id || liveRun?.salesforce_id || ticket?.sfdcCaseId;
      const rawTargetUrl = res?.results?.url || res?.url || liveRun?.salesforce_url || ticket?.sfdcUrl;
      const targetUrl = formatSalesforceUrl(recordId, rawTargetUrl);
      if (!isPasswordResetTicket && targetUrl && (res.status === 'resolved' || res.status === 'success')) {
        apiService.openInChrome(targetUrl);
      }
    } catch (err) {
      clearInterval(pollInterval);
      console.error("Agent execution failed:", err);
      setExecutionError(formatErrorMessage(err, "Failed to execute agent resolution"));
      setIsExecuting(false);
    }
  };

  // Determine completion state for each workflow step matching real-time agent processing
  const getStepStatus = (stepNumber) => {
    if (isResolved && !isExecuting) {
      return 'completed';
    }

    let currentActiveStep = activeAgentStep;
    if (liveRun && liveRun.steps) {
      const runningIdx = liveRun.steps.findIndex(s => s.status === 'running');
      if (runningIdx !== -1) {
        currentActiveStep = Math.min(4, Math.floor(runningIdx / 2) + 1);
      } else if (liveRun.status === 'completed') {
        return 'completed';
      } else if (liveRun.current_step !== undefined) {
        currentActiveStep = Math.min(4, Math.floor(liveRun.current_step / 2) + 1);
      }
    }

    if (stepNumber < currentActiveStep) return 'completed';
    if (stepNumber === currentActiveStep) return 'active';
    return 'pending';
  };

  const getCodeStepStatus = (stepNumber) => {
    if (!codeTask || !codeTask.has_task) {
      if (stepNumber === 1) return 'completed';
      if (stepNumber === 2) return isInvestigatingCode ? 'active' : 'pending';
      return 'pending';
    }
    const st = (codeTask.status || '').toUpperCase();
    if (st === 'PR_CREATED') return 'completed';
    if (stepNumber === 1) return 'completed';
    if (stepNumber === 2) {
      if (st === 'PENDING_APPROVAL' || isApprovingCode) return 'active';
      return 'completed';
    }
    if (stepNumber === 3) {
      if (st === 'APPROVED' || st === 'RUNNING' || isExecutingCode) return 'active';
      if (st === 'COMPLETED' || st === 'PR_CREATED') return 'completed';
      return 'pending';
    }
    if (stepNumber === 4) {
      if (st === 'COMPLETED' || isPublishingPr) return 'active';
      if (st === 'PR_CREATED') return 'completed';
      return 'pending';
    }
    return 'pending';
  };

  const workflowSteps = isCodeEngineeringTicket ? [
    {
      num: 1,
      title: 'TICKET INTAKE',
      desc: 'Authorizes ticket & resolves repository mapping',
      status: getCodeStepStatus(1)
    },
    {
      num: 2,
      title: 'CODE REASONER',
      desc: 'AST code analysis, root cause & staged plan',
      status: getCodeStepStatus(2)
    },
    {
      num: 3,
      title: 'SANDBOX WORKER',
      desc: 'Isolated sandbox code execution & test suite',
      status: getCodeStepStatus(3)
    },
    {
      num: 4,
      title: 'GITHUB & JIRA SYNC',
      desc: 'Pull request generated & milestones synchronized',
      status: getCodeStepStatus(4)
    }
  ] : [
    {
      num: 1,
      title: 'INGESTION AGENT',
      desc: 'Captures & parses Jira support ticket',
      status: getStepStatus(1)
    },
    {
      num: 2,
      title: 'AI REASONER',
      desc: 'Plans resolution & evaluates security risk',
      status: getStepStatus(2)
    },
    {
      num: 3,
      title: String(specialistName || 'Specialist Agent').toUpperCase(),
      desc: step3Action,
      status: getStepStatus(3)
    },
    {
      num: 4,
      title: 'SALESFORCE SYNC AGENT',
      desc: step4Action,
      status: getStepStatus(4)
    }
  ];

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200">
      {/* Breadcrumbs & Meta Bar */}
      <div className="flex items-center justify-between pb-1">
        <div className="flex items-center gap-2 text-xs font-semibold text-on-surface-variant">
          <button onClick={() => navigate('/tickets')} className="hover:text-on-surface transition-colors font-bold">Tickets</button>
          <span className="text-outline-variant">/</span>
          <span className="text-on-surface font-extrabold">{String(ticket.id || '')}</span>
          <span className="text-outline-variant">/</span>
          <span className="text-secondary font-bold">AI Agent Resolution Workspace</span>
        </div>
        <div className="flex items-center gap-4 text-xs font-semibold">
          <span className="flex items-center gap-1.5 text-on-surface-variant">
            <span className="h-2 w-2 rounded-full bg-secondary animate-pulse"></span>
            AI Agent Live Pipeline
          </span>
          <span className="text-outline-variant">|</span>
          <span className="text-on-surface-variant">Salesforce Org: <code className="font-mono text-xs font-bold text-on-surface">{ticket?.salesforce_org || 'Connected Salesforce Org'}</code></span>
        </div>
      </div>

      {/* Primary Header */}
      <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col xl:flex-row xl:items-center justify-between gap-4">
        <div className="flex flex-col space-y-1.5 min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded text-xs font-extrabold bg-primary-container text-on-primary-container">
              Atlassian Jira
            </span>
            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded text-xs font-extrabold bg-secondary-fixed text-on-secondary-fixed">
              <span className="material-symbols-outlined text-sm">cloud_done</span>
                {String(liveRun?.salesforce_id || '').startsWith('00Q') ? 'Salesforce Lead Connected' : 
                 String(liveRun?.salesforce_id || '').startsWith('001') ? 'Salesforce Account Connected' :
                 (String(liveRun?.salesforce_id || '').startsWith('01I') || String(liveRun?.salesforce_id || '').startsWith('a0')) ? 'Salesforce Custom Object Connected' : 'Salesforce Case Connected'}
            </span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-bold text-on-surface tracking-tight truncate pt-1">
            {String(ticket.id || '')}: {typeof ticket.title === 'string' ? ticket.title : JSON.stringify(ticket.title || '')}
          </h1>
        </div>

        {/* Action Controls */}
        <div className="flex flex-wrap items-center gap-2.5 shrink-0">
          <a 
            className="h-9 px-4 flex items-center gap-1.5 rounded-lg bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-bold transition-colors border border-outline-variant/20 cursor-pointer" 
            href={ticket.jiraUrl || `/browse/${ticket.id}`}
            target="_blank" 
            rel="noopener noreferrer"
          >
            <span>View in Jira</span>
            <span className="material-symbols-outlined text-sm">open_in_new</span>
          </a>


          <button
            onClick={handleResetTicket}
            disabled={isResetting || isExecuting}
            className="h-9 px-3.5 flex items-center gap-1.5 rounded-lg border border-outline-variant/40 bg-surface-container hover:bg-surface-container-high text-on-surface-variant text-xs font-bold transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
            title="Reset ticket status to In Progress and clear stored execution history"
          >
            <span className="material-symbols-outlined text-sm text-secondary">restart_alt</span>
            <span>{isResetting ? "Resetting..." : "Reset Ticket"}</span>
          </button>

          <button
            type="button"
            onClick={handleToggleGuidance}
            disabled={guidanceLoading}
            className={`h-9 px-3.5 flex items-center gap-1.5 rounded-lg border text-xs font-bold transition-all active:scale-95 disabled:opacity-50 cursor-pointer ${
              isGuidanceOpen
                ? 'bg-blue-600 text-white border-blue-600 shadow-xs'
                : 'bg-surface-container hover:bg-surface-container-high text-on-surface border-outline-variant/40'
            }`}
            title="Toggle on-demand Plain Language Solution Guide"
          >
            <span className={`material-symbols-outlined text-sm ${guidanceLoading ? 'animate-spin' : isGuidanceOpen ? 'text-white' : 'text-primary'}`}>
              {guidanceLoading ? 'sync' : 'auto_stories'}
            </span>
            <span>{isGuidanceOpen ? 'Hide Solution Guide' : 'Solution Guide'}</span>
          </button>

          {isCodeEngineeringTicket ? (
            <div className="flex items-center gap-2">
              {(!codeTask || !codeTask.has_task) && (
                <button
                  onClick={handleInvestigateCode}
                  disabled={isInvestigatingCode}
                  className="h-9 px-4 flex items-center gap-1.5 rounded-lg bg-purple-700 hover:bg-purple-800 text-white text-xs font-bold shadow-xs transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
                >
                  <span className="material-symbols-outlined text-sm">{isInvestigatingCode ? 'sync' : 'search_check'}</span>
                  <span>{isInvestigatingCode ? "Investigating..." : "Investigate Code"}</span>
                </button>
              )}
              {codeTask?.status === 'PENDING_APPROVAL' && (
                <button
                  onClick={handleApproveCodePlan}
                  disabled={isApprovingCode}
                  className="h-9 px-4 flex items-center gap-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold shadow-sm transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
                >
                  <span className="material-symbols-outlined text-sm">verified</span>
                  <span>{isApprovingCode ? "Approving..." : "Approve Sandbox Execution"}</span>
                </button>
              )}
              {codeTask?.status === 'APPROVED' && (
                <button
                  onClick={handleExecuteCodeSandbox}
                  disabled={isExecutingCode}
                  className="h-9 px-4 flex items-center gap-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-extrabold shadow-sm transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
                >
                  <span className="material-symbols-outlined text-sm">terminal</span>
                  <span>{isExecutingCode ? "Executing in Sandbox..." : "Run Sandbox Execution"}</span>
                </button>
              )}
              {codeTask?.status === 'COMPLETED' && !codeTask?.pr_number && (
                <button
                  onClick={handlePublishPullRequest}
                  disabled={isPublishingPr}
                  className="h-9 px-4 flex items-center gap-1.5 rounded-lg bg-purple-700 hover:bg-purple-800 text-white text-xs font-bold shadow-sm transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
                >
                  <span className="material-symbols-outlined text-sm">publish</span>
                  <span>{isPublishingPr ? "Creating PR..." : "Publish Pull Request"}</span>
                </button>
              )}
              {codeTask?.pr_number && (
                <a
                  href={codeTask.pr_url || `https://github.com/${codeTask.repository_name}/pull/${codeTask.pr_number}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="h-9 px-3.5 flex items-center gap-1.5 rounded-lg bg-purple-100 border border-purple-300 text-purple-900 text-xs font-bold hover:bg-purple-200 transition-colors cursor-pointer"
                >
                  <span className="material-symbols-outlined text-sm">merge_type</span>
                  <span>PR #{codeTask.pr_number} ({codeTask.pr_status || 'open'})</span>
                  <span className="material-symbols-outlined text-xs">open_in_new</span>
                </a>
              )}
            </div>
          ) : isResolved ? (
            <button 
              onClick={handleExecuteAgent} 
              disabled={isExecuting} 
              className="h-9 py-2.5 px-4 rounded-lg bg-secondary text-on-secondary text-xs font-bold flex items-center justify-center gap-2 shadow-xs transition-colors hover:bg-secondary/90 cursor-pointer disabled:opacity-50"
            >
              <span className="material-symbols-outlined text-sm">{isPasswordResetTicket ? "vpn_key" : "refresh"}</span>
              <span>{isExecuting ? "Executing..." : isPasswordResetTicket ? "Reset Password Again" : "Rerun Agent"}</span>
            </button>
          ) : isPendingApproval ? (
            <div className="flex items-center gap-2">
              <button 
                onClick={() => setIsModalOpen(true)}
                className="h-9 px-3.5 flex items-center gap-1.5 rounded-lg bg-surface-container text-on-surface hover:bg-surface-container-high font-semibold text-xs border border-outline-variant/30 transition-all cursor-pointer"
                title="View security risk & warning details"
              >
                <span className="material-symbols-outlined text-sm text-amber-600">warning</span>
                <span>Warning Details</span>
              </button>

              <button 
                onClick={handleApprovePlan} 
                disabled={isExecuting || isRejecting} 
                className="h-9 px-4 flex items-center gap-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold shadow-sm transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
              >
                <span className="material-symbols-outlined text-sm">verified</span>
                <span>{isExecuting ? "Executing Plan..." : "Approve & Execute Plan"}</span>
              </button>
            </div>
          ) : (
            <button 
              onClick={handleExecuteAgent} 
              disabled={isExecuting} 
              className="h-9 px-4 flex items-center gap-1.5 rounded-lg bg-primary text-on-primary hover:bg-primary/90 text-xs font-bold shadow-xs transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
            >
              <span className="material-symbols-outlined text-sm text-secondary-fixed">{isPasswordResetTicket ? "vpn_key" : "psychology"}</span>
              <span>{isExecuting ? "AI Reasoning..." : isPasswordResetTicket ? "Reset User Password" : "Run AI Agent"}</span>
            </button>
          )}
        </div>
      </div>

      {/* Dynamic Execution Blocker / Approval Pause Alert Banner */}
      {bannerInfo && !isDismissedBanner && (
        <div className="bg-[#fef2f2] border border-[#fecaca] text-[#450a0a] p-4 rounded-xl shadow-xs flex items-start justify-between gap-4 animate-in fade-in duration-200">
          <div className="flex items-start gap-3 min-w-0 flex-1">
            <div className="w-8 h-8 rounded-lg bg-[#fee2e2] flex items-center justify-center shrink-0 text-[#dc2626]">
              <svg className="w-4 h-4 fill-current" viewBox="0 0 24 24">
                <path fillRule="evenodd" d="M9.401 3.003c1.155-2 4.043-2 5.197 0l7.355 12.748c1.154 2-.29 4.5-2.599 4.5H4.645c-2.309 0-3.752-2.5-2.598-4.5L9.4 3.003zM12 8.25a.75.75 0 01.75.75v3.75a.75.75 0 01-1.5 0V9a.75.75 0 01.75-.75zm0 8.25a.75.75 0 100-1.5.75.75 0 000 1.5z" clipRule="evenodd" />
              </svg>
            </div>
            <div className="space-y-1.5 min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h4 className="text-sm font-bold text-gray-900">
                  {bannerInfo.headline}
                </h4>
                <span className="text-xs font-semibold text-[#b91c1c]">
                  {bannerInfo.badge}
                </span>
              </div>
              <p className="text-xs font-bold leading-relaxed text-rose-950 font-mono break-all whitespace-pre-wrap bg-white/80 p-3 rounded-lg border border-rose-200">
                {executionError ? formatErrorMessage(executionError) : bannerInfo.body}
              </p>
              <p className="text-xs text-rose-800 font-medium">
                The agent stopped execution to protect tenant state. Review the error details above or check Jira comments for manual remediation guidance.
              </p>
              {bannerInfo.rawMessage && (
                <div className="pt-0.5">
                  <button
                    type="button"
                    onClick={() => setShowTechDetails(prev => !prev)}
                    className="text-xs font-medium text-[#b91c1c] hover:text-[#991b1b] flex items-center gap-1 transition-colors cursor-pointer select-none"
                  >
                    <span className="text-[10px] leading-none">{showTechDetails ? '▾' : '▸'}</span>
                    <span>For engineers: the original message</span>
                  </button>
                  {showTechDetails && (
                    <div className="mt-2 p-2.5 rounded-lg bg-white/80 border border-[#fecaca] font-mono text-[11px] text-[#450a0a] whitespace-pre-wrap break-all leading-relaxed select-all">
                      {bannerInfo.rawMessage}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              setExecutionError(null);
              setIsDismissedBanner(true);
            }}
            className="text-rose-400 hover:text-rose-700 p-1 rounded-md hover:bg-rose-100 transition-colors cursor-pointer shrink-0"
            title="Dismiss notification"
          >
            <span className="material-symbols-outlined text-base">close</span>
          </button>
        </div>
      )}

      {/* FULL-WIDTH ROW: AI AGENT WORKFLOW BRIEF (Sequential Path Chevron Tracker) */}
      <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
        <div className="flex items-center justify-between border-b border-outline-variant/20 pb-3">
          <span className="text-base font-bold text-on-surface flex items-center gap-2">
            <span className="material-symbols-outlined text-secondary text-lg">smart_toy</span>AI Agent Workflow Brief
          </span>
          {isExecuting ? (
            <span className="inline-flex items-center gap-1.5 px-3 py-0.5 rounded-full bg-blue-100 text-blue-900 border border-blue-300 text-xs font-bold animate-pulse">
              <span className="w-2 h-2 rounded-full bg-blue-600 animate-ping"></span>
              Active Step {activeAgentStep} of 4
            </span>
          ) : isResolved ? (
            <span className="inline-flex items-center gap-1.5 px-3 py-0.5 rounded-full bg-emerald-100 text-emerald-900 border border-emerald-300 text-xs font-bold">
              <span className="material-symbols-outlined text-sm text-emerald-700">check_circle</span>
              Workflow Completed
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 px-3 py-0.5 rounded-full bg-surface-container text-on-surface-variant text-xs font-semibold">
              Ready to Run
            </span>
          )}
        </div>

        {/* Sequential Path Chevron Flow */}
        <div className="grid grid-cols-1 md:grid-cols-4 gap-2 md:gap-0 rounded-xl overflow-hidden border border-outline-variant/20 bg-surface-container-low">
          {workflowSteps.map((st, idx) => {
            const isCompleted = st.status === 'completed';
            const isActive = st.status === 'active';

            // Polygon clip paths for interlocking chevrons on desktop
            let clipPathStyle = 'polygon(0% 0%, calc(100% - 16px) 0%, 100% 50%, calc(100% - 16px) 100%, 0% 100%, 16px 50%)';
            if (idx === 0) {
              clipPathStyle = 'polygon(0% 0%, calc(100% - 16px) 0%, 100% 50%, calc(100% - 16px) 100%, 0% 100%)';
            } else if (idx === workflowSteps.length - 1) {
              clipPathStyle = 'polygon(0% 0%, 100% 0%, 100% 100%, 0% 100%, 16px 50%)';
            }

            return (
              <div
                key={idx}
                style={{ clipPath: typeof window !== 'undefined' && window.innerWidth >= 768 ? clipPathStyle : undefined }}
                className={`relative px-5 py-3.5 flex flex-col justify-center gap-1 transition-all duration-300 ${
                  idx > 0 ? 'md:-ml-3.5' : ''
                } ${
                  isCompleted
                    ? 'bg-emerald-600 text-white shadow-inner'
                    : isActive
                    ? 'bg-blue-600 text-white shadow-md ring-2 ring-blue-400/50'
                    : 'bg-surface-container-low text-on-surface'
                }`}
              >
                {/* Header row: Checkmark or Step Number + Title */}
                <div className="flex items-center gap-2 min-w-0">
                  {isCompleted ? (
                    <span className="w-5 h-5 rounded-full bg-white text-emerald-700 flex items-center justify-center font-black text-xs shrink-0 shadow-xs">
                      ✓
                    </span>
                  ) : isActive ? (
                    <span className="w-5 h-5 rounded-full bg-white text-blue-700 flex items-center justify-center font-extrabold text-xs shrink-0 animate-pulse">
                      {st.num}
                    </span>
                  ) : (
                    <span className="w-5 h-5 rounded-full bg-outline-variant/30 text-on-surface-variant flex items-center justify-center font-bold text-xs shrink-0">
                      {st.num}
                    </span>
                  )}

                  <span className={`text-xs font-black uppercase tracking-wide truncate ${
                    isCompleted ? 'text-white' : isActive ? 'text-white' : 'text-on-surface'
                  }`}>
                    {st.title}
                  </span>
                </div>

                {/* Subtitle description: ALWAYS VISIBLE */}
                <p className={`text-[11px] font-medium leading-tight pl-7 ${
                  isCompleted
                    ? 'text-emerald-50'
                    : isActive
                    ? 'text-blue-100'
                    : 'text-on-surface-variant'
                }`}>
                  {st.desc}
                </p>
              </div>
            );
          })}
        </div>
      </div>

      {/* 2-COLUMN MAIN WORKSPACE GRID (8 cols Left / 4 cols Right) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* LEFT COLUMN: Proposed Resolution Plan & Audit Trail (8 cols) */}
        <div className="lg:col-span-8 flex flex-col gap-6">
          {/* On-Demand Solution Guide Section */}
          {isGuidanceOpen ? (
            <ResolutionGuidanceCard 
              guidance={guidanceData} 
              ticket={ticket} 
              loading={guidanceLoading} 
              onClose={() => setIsGuidanceOpen(false)}
              onExecuteAgent={isPendingApproval ? handleApprovePlan : handleExecuteAgent}
              onOpenPasswordModal={() => setIsPasswordModalOpen(true)}
              isExecuting={isExecuting}
            />
          ) : (
            <div className="bg-surface-container-lowest p-4 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="flex items-center gap-3 min-w-0">
                <div className="h-9 w-9 rounded-lg bg-blue-50 text-blue-700 flex items-center justify-center shrink-0">
                  <span className="material-symbols-outlined text-lg">menu_book</span>
                </div>
                <div>
                  <h3 className="text-xs font-bold text-on-surface">Solution Guide &amp; Knowledge Manual</h3>
                  <p className="text-[11px] text-on-surface-variant font-normal">Retrieve standard operating procedures and verified playbook recommendations on demand.</p>
                </div>
              </div>
              <button
                type="button"
                onClick={handleToggleGuidance}
                disabled={guidanceLoading}
                className="h-8 px-3.5 rounded-lg bg-primary text-on-primary text-xs font-bold shadow-xs hover:bg-primary/90 flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50 shrink-0"
              >
                <span className="material-symbols-outlined text-sm">
                  {guidanceLoading ? "sync" : "auto_stories"}
                </span>
                <span>{guidanceLoading ? "Retrieving Knowledge..." : "Show Solution Guide"}</span>
              </button>
            </div>
          )}

          {isCodeEngineeringTicket ? (
            <>
              <ImplementationReviewCard ticketId={targetId} approvedPlan={currentEngineeringPlan} />
              <CodeEngineeringSection
                ticket={ticket}
                codeTask={codeTask}
                prStatus={prStatus}
                onInvestigate={handleInvestigateCode}
                onApprove={handleApproveCodePlan}
                onReject={handleRejectCodePlan}
                onExecuteSandbox={handleExecuteCodeSandbox}
                onPublishPr={handlePublishPullRequest}
                isInvestigating={isInvestigatingCode}
                isApproving={isApprovingCode}
                isExecuting={isExecutingCode}
                isPublishing={isPublishingPr}
                error={executionError}
              />
            </>
          ) : (
            <>
              <ImplementationReviewCard ticketId={targetId} approvedPlan={currentEngineeringPlan} />

          {/* Dynamic Agent Action Brief OR Structured Proposed Resolution Plan */}
          <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-3">
            <div className="flex items-center justify-between">
              <span className="text-base font-bold text-on-surface flex items-center gap-2">
                <span className="material-symbols-outlined text-base text-secondary">
                  {planData?.proposed_plan?.length > 0 ? "assignment" : "psychology"}
                </span>
                {planData?.proposed_plan?.length > 0 ? "Proposed Resolution Plan" : workBriefTitle}
              </span>
              <span className={`px-2.5 py-0.5 rounded text-xs font-extrabold ${
                isPendingApproval 
                  ? "bg-amber-100 text-amber-900 border border-amber-300" 
                  : "bg-secondary-fixed text-on-secondary-fixed"
              }`}>
                {isPendingApproval ? "Awaiting Approval" : briefBadge}
              </span>
            </div>

            {planData?.classification?.complexity_reason && (
              <div className="p-3 rounded-lg bg-amber-100 border-l-4 border-amber-500 text-xs flex flex-col gap-1 shadow-2xs">
                <span className="font-black uppercase text-[11px] text-amber-950 flex items-center gap-1">
                  <span className="material-symbols-outlined text-sm text-amber-800">shield</span>
                  Why Approval is Required &amp; System Impact:
                </span>
                <p className="text-amber-950 text-xs font-bold leading-relaxed">{typeof planData.classification.complexity_reason === 'string' ? planData.classification.complexity_reason : JSON.stringify(planData.classification.complexity_reason)}</p>
              </div>
            )}

            {planData?.before && planData?.expected_after && (
              <div className="p-4 rounded-lg bg-surface-container-low border border-outline-variant/15 space-y-3">
                <span className="font-extrabold text-on-surface block text-[11px] uppercase tracking-wider text-secondary flex items-center gap-1.5">
                  <span className="material-symbols-outlined text-sm">compare_arrows</span>
                  State Transition Plan (Before vs Expected After)
                </span>
                <div className="overflow-x-auto">
                  <table className="w-full text-xs text-left border border-outline-variant/15 rounded-lg overflow-hidden bg-surface-container-lowest">
                    <thead className="bg-surface-container text-[10px] font-extrabold uppercase text-on-surface-variant">
                      <tr>
                        <th className="px-3 py-2">Attribute</th>
                        <th className="px-3 py-2">Current State (Before)</th>
                        <th className="px-3 py-2">Expected State (After)</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-outline-variant/10 font-medium">
                      <tr>
                        <td className="px-3 py-2 font-bold text-on-surface">Is Active</td>
                        <td className="px-3 py-2 font-mono">{String(planData?.before?.is_active ?? 'False')}</td>
                        <td className="px-3 py-2 font-mono text-emerald-700 font-bold">{String(planData?.expected_after?.is_active ?? 'True')}</td>
                      </tr>
                      <tr>
                        <td className="px-3 py-2 font-bold text-on-surface">Profile</td>
                        <td className="px-3 py-2 font-mono">{typeof planData?.before?.profile === 'object' ? JSON.stringify(planData.before.profile) : String(planData?.before?.profile || 'None')}</td>
                        <td className="px-3 py-2 font-mono text-primary font-bold">{typeof planData?.expected_after?.profile === 'object' ? JSON.stringify(planData.expected_after.profile) : String(planData?.expected_after?.profile || 'None')}</td>
                      </tr>
                      <tr>
                        <td className="px-3 py-2 font-bold text-on-surface">Permission Sets</td>
                        <td className="px-3 py-2 font-mono">
                          {Array.isArray(planData?.before?.permission_sets) 
                            ? planData.before.permission_sets.join(', ') 
                            : (planData?.before?.permission_sets ? String(planData.before.permission_sets) : 'None')}
                        </td>
                        <td className="px-3 py-2 font-mono text-secondary font-bold">
                          {Array.isArray(planData?.expected_after?.permission_sets) 
                            ? planData.expected_after.permission_sets.join(', ') 
                            : (planData?.expected_after?.permission_sets ? String(planData.expected_after.permission_sets) : 'None')}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {Array.isArray(planData?.operations) && planData.operations.length > 0 ? (
              <div className="overflow-x-auto">
                <span className="font-extrabold text-on-surface block text-[11px] uppercase tracking-wider text-on-surface-variant mb-2">Planned Access Operations</span>
                <table className="w-full text-xs text-left border border-outline-variant/15 rounded-lg overflow-hidden">
                  <thead className="bg-surface-container text-[10px] font-extrabold uppercase text-on-surface-variant">
                    <tr>
                      <th className="px-2.5 py-2">#</th>
                      <th className="px-2.5 py-2">Operation</th>
                      <th className="px-2.5 py-2">Target User / PermSet</th>
                      <th className="px-2.5 py-2 text-right">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-outline-variant/10 font-medium">
                    {planData.operations.map((op, idx) => (
                      <tr key={idx} className="hover:bg-surface-container-low/50">
                        <td className="px-2.5 py-2 font-mono font-bold text-secondary">{idx + 1}</td>
                        <td className="px-2.5 py-2 font-mono text-primary font-bold">{op.op}</td>
                        <td className="px-2.5 py-2 font-semibold text-on-surface">{op.username_or_email || op.email || op.permission_set_name || op.target_user_id}</td>
                        <td className="px-2.5 py-2 text-right">
                          <span className={`text-[9px] font-extrabold uppercase px-2 py-0.5 rounded border ${
                            op.status === 'completed' ? 'bg-emerald-100 text-emerald-800 border-emerald-300' :
                            'bg-blue-100 text-blue-800 border-blue-300'
                          }`}>
                            {op.status || 'pending'}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : Array.isArray(planData?.proposed_plan) && planData.proposed_plan.length > 0 ? (
              <div className="overflow-x-auto">
                <table className="w-full text-xs text-left border border-outline-variant/15 rounded-lg overflow-hidden">
                  <thead className="bg-surface-container text-[10px] font-extrabold uppercase text-on-surface-variant">
                    <tr>
                      <th className="px-2.5 py-2">Step</th>
                      <th className="px-2.5 py-2">Target</th>
                      <th className="px-2.5 py-2">Action</th>
                      <th className="px-2.5 py-2">Object</th>
                      <th className="px-2.5 py-2 text-right">Risk Level</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-outline-variant/10 font-medium">
                    {planData.proposed_plan.map((step, idx) => (
                      <tr key={idx} className="hover:bg-surface-container-low/50">
                        <td className="px-2.5 py-2 font-mono font-bold text-secondary">{step.step_number || idx + 1}</td>
                        <td className="px-2.5 py-2 font-semibold text-on-surface">{step.target_system}</td>
                        <td className="px-2.5 py-2 font-mono text-[11px] text-primary">{step.action}</td>
                        <td className="px-2.5 py-2 font-medium">{step.object_name}</td>
                        <td className="px-2.5 py-2 text-right">
                          <span className={`text-[9px] font-extrabold uppercase px-2 py-0.5 rounded border ${
                            step.risk_level === 'HIGH' ? 'bg-rose-100 text-rose-800 border-rose-300' :
                            step.risk_level === 'MEDIUM' ? 'bg-amber-100 text-amber-800 border-amber-300' :
                            'bg-emerald-100 text-emerald-800 border-emerald-300'
                          }`}>
                            {step.risk_level}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="space-y-3 text-xs">
                <div className="p-4 rounded-lg bg-surface-container-low border border-outline-variant/15 space-y-2">
                  <span className="font-extrabold text-on-surface block text-[11px] uppercase tracking-wider text-on-surface-variant">Execution Parameters</span>
                  <div className="text-xs font-medium text-on-surface space-y-1.5">
                    {briefParams.map((param, idx) => (
                      <div key={idx}>• <strong>{param.label}</strong>: {param.value}</div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* Golden KB & Federated Confluence Audit Card */}
          <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-3">
            <div className="flex items-center justify-between pb-2 border-b border-outline-variant/15">
              <span className="text-base font-bold text-on-surface flex items-center gap-2">
                <span className="material-symbols-outlined text-base text-primary">auto_stories</span>
                Golden KB &amp; Federated Confluence Audit
              </span>
              <span className="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-emerald-100 text-emerald-800 border border-emerald-300 flex items-center gap-1.5 shadow-2xs">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-600 animate-pulse"></span>
                Zero-Copy RAM Isolated
              </span>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
              <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col gap-1">
                <span className="text-[10px] font-extrabold uppercase text-on-surface-variant flex items-center gap-1">
                  <span className="material-symbols-outlined text-xs text-primary">hub</span>
                  Specialist Cluster
                </span>
                <span className="font-bold text-on-surface text-xs truncate">
                  {typeof ticket.clusterName === 'string' ? ticket.clusterName : (planData?.cluster_name || "Cluster 1: Identity, Access & User Lifecycle")}
                </span>
                <span className="text-[10px] text-secondary font-mono font-semibold">
                  {typeof specialistName === 'string' ? specialistName : "IdentityAccessAgent"}
                </span>
              </div>

              <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col gap-1">
                <span className="text-[10px] font-extrabold uppercase text-on-surface-variant flex items-center gap-1">
                  <span className="material-symbols-outlined text-xs text-secondary">history_edu</span>
                  Canonical Twin Ticket
                </span>
                <span className="font-mono font-bold text-on-surface text-xs">
                  {planData?.twin_ticket_id ? String(planData.twin_ticket_id) : 'None linked'}
                </span>
                <span className="text-[10px] text-on-surface-variant font-medium">
                  RAG Hybrid Pattern Match
                </span>
              </div>

              <div className="p-3 rounded-lg bg-surface-container-low border border-outline-variant/15 flex flex-col gap-1">
                <span className="text-[10px] font-extrabold uppercase text-on-surface-variant flex items-center gap-1">
                  <span className="material-symbols-outlined text-xs text-blue-600">menu_book</span>
                  Confluence Runbook SOP
                </span>
                <span className="font-mono font-bold text-blue-700 text-xs truncate">
                  {planData?.sop_playbook_ref ? String(planData.sop_playbook_ref) : 'No SOP linked'}
                </span>
                {(planData?.sop_url || planData?.confluence_url) && (
                  <a
                    href={planData.sop_url || planData.confluence_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[10px] text-blue-600 hover:underline flex items-center gap-0.5 font-semibold"
                  >
                    <span>Open Confluence Cloud</span>
                    <span className="material-symbols-outlined text-[10px]">open_in_new</span>
                  </a>
                )}
              </div>
            </div>

            <div className="p-2.5 rounded-lg bg-surface-container-low/70 border border-outline-variant/10 text-[11px] text-on-surface-variant flex items-center justify-between">
              <span className="flex items-center gap-1.5 font-medium">
                <span className="material-symbols-outlined text-sm text-emerald-700">verified_user</span>
                <span><strong>Zero-Copy Guarantee:</strong> Confluence SOPs &amp; repositories are fetched on-demand via MCP into ephemeral RAM and purged upon session completion.</span>
              </span>
              <span className="text-[10px] font-mono font-bold text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded border border-emerald-200 shrink-0 ml-2">
                0 Bytes Persisted
              </span>
            </div>
          </div>

          {/* Audit Inspection & Reasoning Trail */}
          <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-3">
            <div className="flex items-center justify-between">
              <span className="text-base font-bold text-on-surface flex items-center gap-2">
                <span className="material-symbols-outlined text-base text-secondary">fact_check</span>Audit Inspection &amp; Reasoning Trail
              </span>
              {liveRun?.run_id && (
                <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-surface-container text-secondary font-bold">
                  Run #{liveRun.run_id}
                </span>
              )}
            </div>

            <div className={`p-3.5 rounded-lg text-xs font-medium leading-relaxed border-l-4 ${liveRun?.status === 'fallback_to_human' ? 'bg-amber-500/10 text-on-surface border-amber-500' : 'bg-surface-container-low text-on-surface border-secondary'}`}>
              <div className="flex items-center justify-between mb-1">
                <span className={`font-extrabold uppercase text-[10px] ${liveRun?.status === 'fallback_to_human' ? 'text-amber-700' : 'text-secondary'}`}>
                  {liveRun?.status === 'fallback_to_human' ? '⚠️ Human Remediation Runbook Required:' : 'Reasoning Trail Log:'}
                </span>
                {liveRun?.fallback_category && (
                  <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-700">
                    {String(liveRun.fallback_category || '')}
                  </span>
                )}
              </div>
              {liveRun?.human_remediation_guidance?.remediation_steps && Array.isArray(liveRun.human_remediation_guidance.remediation_steps) && liveRun.human_remediation_guidance.remediation_steps.length > 0 ? (
                <div className="space-y-2 pt-1">
                  <p className="font-normal text-on-surface leading-normal">{typeof liveRun.human_remediation_guidance.root_cause === 'string' ? liveRun.human_remediation_guidance.root_cause : JSON.stringify(liveRun.human_remediation_guidance.root_cause || '')}</p>
                  <div className="bg-surface-container-lowest p-2.5 rounded border border-outline-variant/20 space-y-1">
                    <span className="text-[10px] font-bold uppercase tracking-wider text-amber-700 block">3-Step Resolution Guide:</span>
                    <ol className="list-decimal list-inside space-y-1 text-xs text-on-surface font-normal">
                      {liveRun.human_remediation_guidance.remediation_steps.map((st, i) => (
                        <li key={i}>{typeof st === 'string' ? st : JSON.stringify(st)}</li>
                      ))}
                    </ol>
                  </div>
                </div>
              ) : (liveRun?.tool_used && liveRun?.status === 'completed') ? (
                <span>
                  AI Reasoner selected tool: <strong className="font-mono text-secondary">{typeof liveRun.tool_used === 'object' ? JSON.stringify(liveRun.tool_used) : String(liveRun.tool_used)}</strong>. Executed on Salesforce org. Created Record ID: <strong className="font-mono text-on-surface">{typeof liveRun.salesforce_id === 'object' ? JSON.stringify(liveRun.salesforce_id) : String(liveRun.salesforce_id || 'Success')}</strong>.
                </span>
              ) : (liveRun?.status === 'awaiting_approval' || planData?.status === 'PENDING_APPROVAL') ? (
                <span>
                  AI Reasoner generated plan: <strong className="font-mono text-amber-700">{typeof (planData?.plan_summary || liveRun?.tool_used) === 'object' ? JSON.stringify(planData?.plan_summary || liveRun?.tool_used) : String(planData?.plan_summary || liveRun?.tool_used || 'Awaiting Approval')}</strong>. Execution paused awaiting authorization.
                </span>
              ) : (executionError || liveRun?.error || liveRun?.status === 'error') ? (
                <div className="space-y-1 text-rose-950">
                  <span className="font-extrabold text-rose-800 text-[11px] block uppercase tracking-wider flex items-center gap-1">
                    <span className="material-symbols-outlined text-sm text-rose-700">warning</span>
                    Execution Blocker Detail:
                  </span>
                  <div className="p-2.5 rounded bg-rose-100/90 border border-rose-300 font-mono text-xs whitespace-pre-wrap break-all text-rose-950 font-semibold">
                    {formatErrorMessage(executionError || liveRun?.error, 'Operation execution encountered a blocker.')}
                  </div>
                </div>
              ) : ticket.agentReasoningText ? (
                typeof ticket.agentReasoningText === 'string' ? ticket.agentReasoningText : JSON.stringify(ticket.agentReasoningText)
              ) : (
                `Awaiting execution. AI Reasoner is prepared to ingest ticket ${String(ticket.id || '')} and delegate to ${specialistName}.`
              )}
            </div>

            <div className="max-h-52 overflow-y-auto space-y-1.5 text-xs text-on-surface-variant pr-1 pt-1 font-mono">
              {liveRun && Array.isArray(liveRun.steps) && liveRun.steps.length > 0 ? (
                liveRun.steps.map((s, idx) => {
                  const timeStr = s.timestamp 
                    ? new Date(s.timestamp * 1000).toLocaleTimeString() 
                    : (liveRun.started_at ? new Date((liveRun.started_at + idx * 1.5) * 1000).toLocaleTimeString() : '—');
                  return (
                    <div key={idx} className="flex items-start justify-between gap-2 py-1 border-b border-outline-variant/10 last:border-0">
                      <div className="flex items-start gap-2 min-w-0">
                        <span className="text-on-surface shrink-0 font-bold">{timeStr}</span>
                        <span className={`truncate ${s.status === 'running' ? 'text-secondary font-bold animate-pulse' : 'text-on-surface'}`}>
                          {typeof s.step === 'string' ? s.step : JSON.stringify(s.step || '')} {s.detail ? `— ${typeof s.detail === 'string' ? s.detail : JSON.stringify(s.detail)}` : ''}
                        </span>
                      </div>
                      <span className={`text-[9px] font-extrabold uppercase px-1.5 py-0.2 rounded shrink-0 ${
                        s.status === 'completed' ? 'bg-emerald-100 text-emerald-800' :
                        s.status === 'running' ? 'bg-blue-100 text-blue-800 animate-pulse' :
                        s.status === 'error' ? 'bg-rose-100 text-rose-800' : 'bg-surface-container text-on-surface-variant'
                      }`}>
                        {String(s.status || '')}
                      </span>
                    </div>
                  );
                })
              ) : ticket.isResolvedByClaude || ticket.agentReasoningText ? (
                <>
                  <div className="flex items-start gap-2"><span className="text-on-surface shrink-0 font-bold">Ingest</span><span>Ticket Ingestion Agent received request {String(ticket.id || '')}</span></div>
                  <div className="flex items-start gap-2"><span className="text-on-surface shrink-0 font-bold">Reasoner</span><span className="text-secondary font-bold">AI Reasoner evaluated and executed resolution</span></div>
                  <div className="flex items-start gap-2"><span className="text-on-surface shrink-0 font-bold">Salesforce</span><span className="text-on-surface font-extrabold">Salesforce Sync created record {String(liveRun?.salesforce_id || ticket.sfdcCaseId || '')}</span></div>
                  <div className="flex items-start gap-2"><span className="text-on-surface shrink-0 font-bold">Jira Sync</span><span>Jira comment and ticket status synchronized</span></div>
                </>
              ) : (
                <div className="flex items-center gap-2 text-on-surface-variant italic py-3">
                  <span className="material-symbols-outlined text-sm text-secondary">pending</span>
                  <span>No live execution run yet. Click "Run AI Agent" above to start live reasoning &amp; audit inspection.</span>
                </div>
              )}
            </div>
          </div>
            </>
          )}
        </div>

        {/* RIGHT COLUMN: Salesforce / GitHub Integration, Jira Incident Info & Requirement Payload (4 cols) */}
        <div className="lg:col-span-4 flex flex-col gap-6">
          {isCodeEngineeringTicket ? (
            <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
              <div className="flex items-center justify-between pb-3 border-b border-outline-variant/20">
                <div className="flex items-center gap-2">
                  <span className="material-symbols-outlined text-purple-700 text-lg">source</span>
                  <span className="text-base font-bold text-on-surface">GitHub Integration</span>
                </div>
                <span className="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-purple-100 text-purple-800 border border-purple-200">
                  Cluster 6
                </span>
              </div>

              <div className="space-y-2.5 text-xs font-semibold">
                <div className="flex items-center justify-between">
                  <span className="text-xs uppercase font-extrabold text-on-surface-variant">Repository</span>
                  <code className="font-mono font-bold text-xs text-purple-800 truncate max-w-[170px]" title={codeTask?.repository_name || ticket?.repositoryName || 'Mapped Repository'}>
                    {codeTask?.repository_name || ticket?.repositoryName || 'Mapped Repository'}
                  </code>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs uppercase font-extrabold text-on-surface-variant">Branch</span>
                  <code className="font-mono text-xs text-slate-700 truncate max-w-[170px]">
                    {codeTask?.branch || 'feature/AMS-code-fix'}
                  </code>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs uppercase font-extrabold text-on-surface-variant">PR Status</span>
                  <span className={`px-2 py-0.5 rounded font-extrabold text-[11px] ${
                    codeTask?.pr_number ? 'bg-purple-100 text-purple-800 border border-purple-200' : 'bg-slate-100 text-slate-600'
                  }`}>
                    {codeTask?.pr_number ? `#${codeTask.pr_number} (${typeof codeTask?.pr_status === 'string' ? codeTask.pr_status : 'open'})` : 'Pending Sandbox'}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs uppercase font-extrabold text-on-surface-variant">CI Checks</span>
                  <span className={`px-2 py-0.5 rounded font-extrabold text-[11px] ${
                    (typeof codeTask?.ci_status === 'string' && codeTask.ci_status === 'success') ? 'bg-emerald-100 text-emerald-800' :
                    (typeof codeTask?.ci_status === 'string' && codeTask.ci_status === 'failure') ? 'bg-rose-100 text-rose-800' : 'bg-slate-100 text-slate-600'
                  }`}>
                    {typeof codeTask?.ci_status === 'string' ? codeTask.ci_status : (typeof codeTask?.ci_status?.status === 'string' ? codeTask.ci_status.status : (typeof codeTask?.ci_status?.state === 'string' ? codeTask.ci_status.state : 'Pending'))}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs uppercase font-extrabold text-on-surface-variant">Commit SHA</span>
                  <code className="font-mono text-xs text-slate-700">
                    {codeTask?.commit_sha ? codeTask.commit_sha.slice(0, 7) : 'Pending'}
                  </code>
                </div>
              </div>

              {codeTask?.pr_url ? (
                <a
                  href={codeTask.pr_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="w-full py-2.5 px-4 rounded-lg bg-purple-700 text-white text-xs font-bold flex items-center justify-center gap-2 shadow-xs transition-colors hover:bg-purple-800 cursor-pointer"
                >
                  <span>Open PR on GitHub</span>
                  <span className="material-symbols-outlined text-sm">open_in_new</span>
                </a>
              ) : (
                <div className="w-full py-2 px-3 rounded-lg bg-surface-container text-on-surface-variant text-xs font-medium flex items-center justify-center gap-1.5 border border-outline-variant/30 text-center">
                  <span className="material-symbols-outlined text-sm">schedule</span>
                  <span>PR created after sandbox pass</span>
                </div>
              )}
            </div>
          ) : (
            <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
              <div className="flex items-center justify-between pb-3 border-b border-outline-variant/20">
                <div className="flex items-center gap-2">
                  <span className="material-symbols-outlined text-secondary text-lg">cloud_done</span>
                  <span className="text-base font-bold text-on-surface">Salesforce Integration</span>
                </div>
              </div>

              <div className="space-y-2.5 text-xs font-semibold">
                <div className="flex items-center justify-between">
                  <span className="text-xs uppercase font-extrabold text-on-surface-variant">
                    {String(liveRun?.salesforce_id || '').startsWith('001') ? 'Account Record ID' : 
                     String(liveRun?.salesforce_id || '').startsWith('00Q') ? 'Lead Record ID' : 
                     (String(liveRun?.salesforce_id || '').startsWith('01I') || String(liveRun?.salesforce_id || '').startsWith('a0')) ? 'Custom Object ID' : 'Salesforce Record ID'}
                  </span>
                  <code className="font-mono font-extrabold text-xs text-secondary">
                    {isResolved ? String(liveRun?.salesforce_id || ticket.sfdcCaseId || 'Synced') : 'Pending Execution'}
                  </code>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs uppercase font-extrabold text-on-surface-variant">Status</span>
                  <span className="px-2 py-0.5 rounded bg-secondary-fixed text-on-secondary-fixed font-extrabold text-[11px]">
                    {isResolved ? 'Synced to Salesforce' : 'Pending Execution'}
                  </span>
                </div>
              </div>

              {(() => {
                const recordId = liveRun?.salesforce_id || ticket.sfdcCaseId || '';
                const rawSfUrl = liveRun?.salesforce_url || ticket.sfdcUrl || '';
                const finalSfUrl = formatSalesforceUrl(recordId, rawSfUrl, liveRun?.salesforce_instance_url);
                const hasVerifiedLink = isResolved && finalSfUrl && !finalSfUrl.includes('/lightning/o/Case/home');

                if (!hasVerifiedLink) {
                  return (
                    <div className="w-full py-2 px-3 rounded-lg bg-surface-container text-on-surface-variant text-xs font-medium flex items-center justify-center gap-1.5 border border-outline-variant/30 text-center">
                      <span className="material-symbols-outlined text-sm">link_off</span>
                      <span>No verified Salesforce link</span>
                    </div>
                  );
                }

                return (
                  <a 
                    href={finalSfUrl} 
                    target="_blank" 
                    rel="noopener noreferrer"
                    className="w-full py-2.5 px-4 rounded-lg bg-primary text-on-primary text-xs font-bold flex items-center justify-center gap-2 shadow-xs transition-colors hover:bg-primary/90 cursor-pointer"
                  >
                    <span>Open in Salesforce</span>
                    <span className="material-symbols-outlined text-sm">open_in_new</span>
                  </a>
                );
              })()}
            </div>
          )}

          {/* Jira Incident Info (Moved Down to Sidebar) */}
          <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
            <div className="flex items-center justify-between pb-3 border-b border-outline-variant/20">
              <span className="text-base font-bold text-on-surface flex items-center gap-2">
                <span className="material-symbols-outlined text-secondary text-lg">fact_check</span>Jira Incident Info
              </span>
            </div>
            <div className="space-y-3 text-sm font-medium">
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase font-extrabold text-on-surface-variant">Key</span>
                <code className="font-mono text-xs font-extrabold text-secondary">{String(ticket.id || '')}</code>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase font-extrabold text-on-surface-variant">Reporter</span>
                <span className="text-on-surface font-semibold">
                  {typeof ticket.reporter === 'object' ? (ticket.reporter?.displayName || 'Manya Vishwakarma') : String(ticket.reporter || 'Manya Vishwakarma')}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase font-extrabold text-on-surface-variant">Target Org</span>
                <span className="text-on-surface font-semibold">{ticket?.salesforce_org || 'Connected Salesforce Org'}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase font-extrabold text-on-surface-variant">Priority</span>
                <span className="font-bold text-on-surface">{String(ticket.severity || 'Medium')}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase font-extrabold text-on-surface-variant">Status</span>
                <span className="px-2.5 py-0.5 rounded bg-secondary-fixed text-on-secondary-fixed font-extrabold text-xs">
                  {isResolved ? 'Resolved' : isPendingApproval ? 'Pending Approval' : (ticket.status || 'In Progress')}
                </span>
              </div>
            </div>
          </div>

          {/* Jira Requirement Payload (Moved Down to Sidebar) */}
          <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-3">
            <span className="text-base font-bold text-on-surface flex items-center gap-2">
              <span className="material-symbols-outlined text-base text-on-surface-variant">description</span>Jira Requirement Payload
            </span>
            <div className="p-4 rounded-lg bg-surface-container-low text-xs font-medium text-on-surface leading-relaxed relative overflow-hidden border border-outline-variant/15">
              <div className="absolute left-0 top-0 bottom-0 w-1 bg-secondary"></div>
              "{typeof ticket.summary === 'string' ? ticket.summary : (typeof ticket.title === 'string' ? ticket.title : JSON.stringify(ticket.summary || ''))}"
            </div>
          </div>
        </div>
      </div>

      {/* Tier 2 (L2) Warning & Permission Approval Pop-Up Modal */}
      <ApprovalWarningModal
        isOpen={isModalOpen}
        onClose={() => setIsModalOpen(false)}
        ticket={ticket}
        planData={planData}
        onApproved={() => {
          refreshTickets();
          refreshWorkspaceData(true);
        }}
        onRejected={() => {
          refreshTickets();
          refreshWorkspaceData(true);
        }}
      />

      {/* Human-in-the-Loop Password Reset Pop-Up Modal */}
      <PasswordResetModal
        isOpen={isPasswordModalOpen}
        onClose={() => {
          setIsPasswordModalOpen(false);
          setPasswordResetError(null);
        }}
        ticket={ticket}
        onResetSubmit={handlePasswordResetSubmit}
        isExecuting={isExecuting}
        error={passwordResetError}
      />
    </div>
  );
}
