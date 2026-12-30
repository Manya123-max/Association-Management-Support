import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  Network,
  ExternalLink,
  RotateCcw,
  BookOpen,
  Play,
  Eye,
  Badge,
  Library,
  Cloud,
  CheckCircle2,
  Clock,
  ClipboardList,
  Inbox,
  FileText,
  RefreshCw,
  AlertTriangle,
  Shield,
  KeyRound,
  GitPullRequest,
  Terminal,
  X
} from 'lucide-react';
import { useTickets } from '../hooks/useTickets';
import { apiService, formatSalesforceUrl } from '../services/apiService';
import { ApprovalWarningModal } from '../components/ApprovalWarningModal';
import { ResolutionGuidanceCard } from '../components/guidance/ResolutionGuidanceCard';
import { PasswordResetModal } from '../components/PasswordResetModal';
import { CodeEngineeringSection } from '../components/CodeEngineeringSection';
import { EngineeringPlanCard } from '../components/workspace/EngineeringPlanCard';
import { ImplementationReviewCard } from '../components/workspace/ImplementationReviewCard';
import { WorkflowBriefTracker } from '../components/workspace/WorkflowBriefTracker';
import { WorkspaceAuditCard } from '../components/workspace/WorkspaceAuditCard';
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
    ticketFullText.includes('github') ||
    ticketFullText.includes('github.com/') ||
    ticketFullText.includes('lwc') ||
    ticketFullText.includes('lightning web component') ||
    ticketFullText.includes('apex') ||
    (ticketFullText.includes('code') && (ticketFullText.includes('fix') || ticketFullText.includes('repo')))
  );

  // On-demand guidance retrieval handler
  const fetchGuidance = useCallback(async () => {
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
  }, [targetId, isCodeEngineeringTicket]);

  const handleToggleGuidance = useCallback(async () => {
    if (isGuidanceOpen) {
      setIsGuidanceOpen(false);
      return;
    }
    setIsGuidanceOpen(true);
    // An "unavailable" guide is never reused: reopening (or Try again) asks the server again.
    if (guidanceData && !['unavailable', 'stale'].includes(guidanceData.status)) return;
    await fetchGuidance();
  }, [isGuidanceOpen, guidanceData, fetchGuidance]);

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

    const unsubscribe = apiService.subscribeToEvents(() => {
      refreshWorkspaceData(true);
    });
    const pollInterval = setInterval(() => {
      refreshWorkspaceData(true);
    }, 5000);

    try {
      const payload = planData?.plan_hash ? { plan_hash: planData.plan_hash } : {};
      const res = await apiService.approvePlan(targetId, payload);
      unsubscribe();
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
      unsubscribe();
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

    const unsubscribe = apiService.subscribeToEvents(() => {
      refreshWorkspaceData(true);
    });
    const pollInterval = setInterval(() => {
      refreshWorkspaceData(true);
    }, 5000);

    try {
      const res = await apiService.processTicket(targetId);
      unsubscribe();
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
      unsubscribe();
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
    const st = (codeTask?.status || '').toUpperCase();
    if (st === 'PR_CREATED') return 'completed';
    if (stepNumber === 1) return 'completed';
    if (guidanceData) return 'completed';
    if (guidanceLoading) {
      if (stepNumber === 2 || stepNumber === 3) return 'active';
      return 'pending';
    }
    return 'pending';
  };

  const workflowSteps = isCodeEngineeringTicket ? [
    {
      num: 1,
      title: 'TICKET INTAKE',
      desc: 'Authorizes ticket & resolves GitHub repository mapping',
      status: getCodeStepStatus(1)
    },
    {
      num: 2,
      title: 'REPO INSPECTION',
      desc: 'Checks LWC, Apex & metadata files in GitHub (read-only)',
      status: getCodeStepStatus(2)
    },
    {
      num: 3,
      title: 'ROOT CAUSE ANALYSIS',
      desc: 'Correlates ticket issue with source code & permissions',
      status: getCodeStepStatus(3)
    },
    {
      num: 4,
      title: 'SOLUTION GUIDE',
      desc: 'Generates step-by-step remediation guide for the admin',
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
    <div className="flex flex-col w-full gap-4 font-poppins pb-8">
      {/* Workspace Context Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[12px] font-medium">
          <button
            type="button"
            onClick={() => navigate('/tickets')}
            className="text-rn-ink-secondary hover:text-rn-primary cursor-pointer"
          >
            Tickets
          </button>
          <span className="text-rn-ink-secondary">/</span>
          <span className="font-sourcecode text-[12px] text-rn-ink">{String(ticket.id || '')}</span>
          <span className="text-rn-ink-secondary">/</span>
          <span className="text-rn-primary">AI Agent Resolution Workspace</span>
        </div>

        <div className="flex items-center gap-3">
          <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-primary">
            <Network className="w-4 h-4 text-rn-ink" aria-hidden="true" />
            AI Agent Live Pipeline
          </span>
        </div>
      </div>

      {/* Ticket Header Card */}
      <section className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-wrap items-center justify-between gap-4">
        <div className="min-w-0 flex-1 flex flex-col gap-1">
          <h1 className="font-headline text-[18px] leading-[26px] tracking-[-0.2px] font-semibold text-rn-ink">
            <span className="font-sourcecode text-rn-primary mr-1.5">{String(ticket.id || '')}:</span>
            {typeof ticket.title === 'string' ? ticket.title : JSON.stringify(ticket.title || '')}
          </h1>
        </div>

        {/* Action Controls */}
        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <a
            href={ticket.jiraUrl || `/browse/${ticket.id}`}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-rn-surface text-rn-ink border border-rn-border hover:bg-rn-surface-muted text-[13px] font-medium transition-colors cursor-pointer"
          >
            <span>View in Jira</span>
            <ExternalLink className="w-4 h-4 text-rn-ink" aria-hidden="true" />
          </a>

          <button
            type="button"
            onClick={handleResetTicket}
            disabled={isResetting || isExecuting}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-rn-surface text-rn-ink border border-rn-border hover:bg-rn-surface-muted text-[13px] font-medium transition-colors disabled:opacity-50 cursor-pointer"
            title="Reset ticket status to In Progress and clear stored execution history"
          >
            <RotateCcw className={`w-4 h-4 text-rn-ink ${isResetting ? 'animate-spin' : ''}`} aria-hidden="true" />
            <span>{isResetting ? 'Resetting...' : 'Reset Ticket'}</span>
          </button>

          <button
            type="button"
            onClick={handleToggleGuidance}
            disabled={guidanceLoading}
            className={`inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border text-[13px] font-medium transition-colors disabled:opacity-50 cursor-pointer ${
              isGuidanceOpen
                ? 'bg-rn-info text-white border-rn-info'
                : 'bg-rn-surface text-rn-ink border-rn-border hover:bg-rn-surface-muted'
            }`}
            title="Toggle on-demand Plain Language Solution Guide"
          >
            <BookOpen className={`w-4 h-4 ${isGuidanceOpen ? 'text-white' : 'text-rn-ink'}`} aria-hidden="true" />
            <span>{isGuidanceOpen ? 'Hide Solution Guide' : 'Solution Guide'}</span>
          </button>

          {isCodeEngineeringTicket ? (
            <div className="flex items-center gap-2">
              {codeTask?.status === 'PENDING_APPROVAL' && (
                <button
                  type="button"
                  onClick={handleApproveCodePlan}
                  disabled={isApprovingCode}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rn-success text-white hover:opacity-90 text-[13px] font-medium disabled:opacity-50 cursor-pointer"
                >
                  <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
                  <span>{isApprovingCode ? 'Approving...' : 'Approve Sandbox Execution'}</span>
                </button>
              )}
              {codeTask?.status === 'APPROVED' && (
                <button
                  type="button"
                  onClick={handleExecuteCodeSandbox}
                  disabled={isExecutingCode}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rn-primary text-white hover:bg-rn-primary-hover text-[13px] font-medium disabled:opacity-50 cursor-pointer"
                >
                  <Terminal className="w-4 h-4" aria-hidden="true" />
                  <span>{isExecutingCode ? 'Executing in Sandbox...' : 'Run Sandbox Execution'}</span>
                </button>
              )}
              {codeTask?.status === 'COMPLETED' && !codeTask?.pr_number && (
                <button
                  type="button"
                  onClick={handlePublishPullRequest}
                  disabled={isPublishingPr}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rn-primary text-white hover:bg-rn-primary-hover text-[13px] font-medium disabled:opacity-50 cursor-pointer"
                >
                  <GitPullRequest className="w-4 h-4" aria-hidden="true" />
                  <span>{isPublishingPr ? 'Creating PR...' : 'Publish Pull Request'}</span>
                </button>
              )}
              {codeTask?.pr_number && (
                <a
                  href={codeTask.pr_url || `https://github.com/${codeTask.repository_name}/pull/${codeTask.pr_number}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-rn-primary-container border border-rn-primary-border text-rn-on-primary-container text-[13px] font-medium hover:opacity-90 cursor-pointer"
                >
                  <GitPullRequest className="w-4 h-4" aria-hidden="true" />
                  <span>PR #{codeTask.pr_number} ({codeTask.pr_status || 'open'})</span>
                  <ExternalLink className="w-3.5 h-3.5" aria-hidden="true" />
                </a>
              )}
            </div>
          ) : isResolved ? (
            <button
              type="button"
              onClick={handleExecuteAgent}
              disabled={isExecuting}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rn-primary text-white hover:bg-rn-primary-hover text-[14px] font-medium transition-colors disabled:opacity-50 cursor-pointer"
            >
              {isPasswordResetTicket ? (
                <KeyRound className="w-4 h-4" aria-hidden="true" />
              ) : (
                <RefreshCw className={`w-4 h-4 ${isExecuting ? 'animate-spin' : ''}`} aria-hidden="true" />
              )}
              <span>{isExecuting ? 'Executing...' : isPasswordResetTicket ? 'Reset Password Again' : 'Rerun Agent'}</span>
            </button>
          ) : isPendingApproval ? (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setIsModalOpen(true)}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-rn-warning-bg text-rn-warning-text border border-rn-warning-border hover:opacity-90 text-[13px] font-medium cursor-pointer"
                title="View security risk & warning details"
              >
                <AlertTriangle className="w-4 h-4" aria-hidden="true" />
                <span>Warning Details</span>
              </button>

              <button
                type="button"
                onClick={handleApprovePlan}
                disabled={isExecuting || isRejecting}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rn-success text-white hover:opacity-90 text-[14px] font-medium disabled:opacity-50 cursor-pointer"
              >
                <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
                <span>{isExecuting ? 'Executing Plan...' : 'Approve & Execute Plan'}</span>
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={handleExecuteAgent}
              disabled={isExecuting}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rn-primary text-white hover:bg-rn-primary-hover text-[14px] font-medium transition-colors disabled:opacity-50 cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rn-primary focus-visible:ring-offset-2"
            >
              {isPasswordResetTicket ? (
                <KeyRound className="w-[18px] h-[18px]" aria-hidden="true" />
              ) : (
                <Play className="w-[18px] h-[18px]" aria-hidden="true" />
              )}
              <span>
                {isExecuting ? 'AI Reasoning...' : isPasswordResetTicket ? 'Reset User Password' : 'Run AI Agent'}
              </span>
            </button>
          )}
        </div>
      </section>

      {/* Dynamic Execution Blocker / Approval Pause Alert Banner */}
      {bannerInfo && !isDismissedBanner && (
        <div className="bg-rn-danger-bg border border-rn-danger-border text-rn-danger-text p-4 rounded-[12px] shadow-sm flex items-start justify-between gap-4">
          <div className="flex items-start gap-3 min-w-0 flex-1">
            <div className="w-8 h-8 rounded-lg bg-white border border-rn-danger-border flex items-center justify-center shrink-0 text-rn-danger">
              <AlertTriangle className="w-4 h-4" aria-hidden="true" />
            </div>
            <div className="space-y-1.5 min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h4 className="text-[14px] font-semibold text-rn-ink">{bannerInfo.headline}</h4>
                <span className="text-[12px] font-medium text-rn-danger-text">{bannerInfo.badge}</span>
              </div>
              <p className="text-[12px] font-sourcecode break-all whitespace-pre-wrap bg-white p-3 rounded-lg border border-rn-danger-border text-rn-ink">
                {executionError ? formatErrorMessage(executionError) : bannerInfo.body}
              </p>
              <p className="text-[12px] text-rn-danger-text">
                The agent stopped execution to protect tenant state. Review the details above or check Jira comments for manual remediation guidance.
              </p>
              {bannerInfo.rawMessage && (
                <div>
                  <button
                    type="button"
                    onClick={() => setShowTechDetails((prev) => !prev)}
                    className="text-[12px] font-medium text-rn-danger-text hover:underline flex items-center gap-1 cursor-pointer select-none"
                  >
                    <span>{showTechDetails ? '▾' : '▸'}</span>
                    <span>For engineers: the original message</span>
                  </button>
                  {showTechDetails && (
                    <div className="mt-2 p-2.5 rounded-lg bg-white border border-rn-danger-border font-sourcecode text-[11px] text-rn-ink whitespace-pre-wrap break-all select-all">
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
            className="text-rn-danger-text hover:opacity-75 p-1 rounded-lg cursor-pointer shrink-0"
            title="Dismiss notification"
            aria-label="Dismiss notification"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* AI Agent Workflow Brief */}
      <WorkflowBriefTracker
        isExecuting={isExecuting}
        activeAgentStep={activeAgentStep}
        isResolved={isResolved}
        workflowSteps={workflowSteps}
      />

      {/* 12-Column Workspace Split */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Left 8 Columns */}
        <div className="lg:col-span-8 flex flex-col gap-4">
          {/* Solution Guide & Knowledge Manual */}
          {isGuidanceOpen ? (
            <ResolutionGuidanceCard
              guidance={guidanceData}
              ticket={ticket}
              loading={guidanceLoading}
              onClose={() => setIsGuidanceOpen(false)}
              onRetry={fetchGuidance}
              onExecuteAgent={
                isCodeEngineeringTicket
                  ? null
                  : isPendingApproval
                  ? handleApprovePlan
                  : handleExecuteAgent
              }
              onOpenPasswordModal={() => setIsPasswordModalOpen(true)}
              isExecuting={isExecuting}
            />
          ) : (
            <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <div className="flex items-center gap-3 flex-1 min-w-0">
                <span className="w-9 h-9 rounded-lg bg-rn-info-bg text-rn-info-text border border-rn-info-border flex items-center justify-center shrink-0">
                  <BookOpen className="w-5 h-5 text-rn-ink" aria-hidden="true" />
                </span>
                <div className="min-w-0">
                  <h2 className="text-[15px] font-semibold text-rn-ink">
                    Solution Guide &amp; Knowledge Manual
                  </h2>
                  <p className="text-[13px] text-rn-ink-secondary">
                    Retrieve standard operating procedures and verified playbook recommendations on demand.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={handleToggleGuidance}
                disabled={guidanceLoading}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-rn-surface border border-rn-border text-rn-ink hover:bg-rn-surface-muted text-[13px] font-medium shrink-0 cursor-pointer disabled:opacity-50"
              >
                <Eye className="w-4 h-4 text-rn-ink" aria-hidden="true" />
                <span>{guidanceLoading ? 'Retrieving Knowledge...' : 'Show Solution Guide'}</span>
              </button>
            </div>
          )}

          {isCodeEngineeringTicket ? (
            <>
              <EngineeringPlanCard ticketId={targetId} onPlanUpdated={setCurrentEngineeringPlan} />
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
              <EngineeringPlanCard ticketId={targetId} onPlanUpdated={setCurrentEngineeringPlan} />
              <ImplementationReviewCard ticketId={targetId} approvedPlan={currentEngineeringPlan} />

              {/* Specialist Work Brief OR Proposed Resolution Plan */}
              <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Badge className="w-[18px] h-[18px] text-rn-ink" aria-hidden="true" />
                    <h2 className="text-[15px] font-semibold text-rn-ink">
                      {planData?.proposed_plan?.length > 0 ? 'Proposed Resolution Plan' : workBriefTitle}
                    </h2>
                  </div>
                  <span
                    className={`px-2.5 py-0.5 rounded-[6px] text-[12px] font-medium border ${
                      isPendingApproval
                        ? 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border'
                        : 'bg-rn-primary-container text-rn-on-primary-container border-rn-primary-border'
                    }`}
                  >
                    {isPendingApproval ? 'Awaiting Approval' : briefBadge}
                  </span>
                </div>

                {planData?.classification?.complexity_reason && (
                  <div className="p-3 rounded-lg bg-rn-warning-bg border border-rn-warning-border text-[13px] flex flex-col gap-1">
                    <span className="font-medium text-[12px] text-rn-warning-text flex items-center gap-1.5 uppercase">
                      <Shield className="w-4 h-4" aria-hidden="true" />
                      Why Approval is Required &amp; System Impact
                    </span>
                    <p className="text-rn-ink text-[13px]">
                      {typeof planData.classification.complexity_reason === 'string'
                        ? planData.classification.complexity_reason
                        : JSON.stringify(planData.classification.complexity_reason)}
                    </p>
                  </div>
                )}

                {planData?.before && planData?.expected_after && (
                  <div className="p-4 rounded-lg bg-rn-surface-muted border border-rn-border space-y-2">
                    <span className="text-[12px] font-medium uppercase tracking-wider text-rn-ink-variant block">
                      State Transition Plan (Before vs Expected After)
                    </span>
                    <div className="overflow-x-auto">
                      <table className="w-full text-[13px] text-left border border-rn-border rounded-lg overflow-hidden bg-rn-surface">
                        <thead className="bg-rn-surface-muted text-[11px] font-medium uppercase text-rn-ink-variant border-b border-rn-border">
                          <tr>
                            <th className="px-3 py-2">Attribute</th>
                            <th className="px-3 py-2">Current State (Before)</th>
                            <th className="px-3 py-2">Expected State (After)</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-rn-border">
                          <tr>
                            <td className="px-3 py-2 font-medium text-rn-ink">Is Active</td>
                            <td className="px-3 py-2 font-sourcecode text-[12px]">
                              {String(planData?.before?.is_active ?? 'False')}
                            </td>
                            <td className="px-3 py-2 font-sourcecode text-[12px] text-rn-success-text font-medium">
                              {String(planData?.expected_after?.is_active ?? 'True')}
                            </td>
                          </tr>
                          <tr>
                            <td className="px-3 py-2 font-medium text-rn-ink">Profile</td>
                            <td className="px-3 py-2 font-sourcecode text-[12px]">
                              {typeof planData?.before?.profile === 'object'
                                ? JSON.stringify(planData.before.profile)
                                : String(planData?.before?.profile || 'None')}
                            </td>
                            <td className="px-3 py-2 font-sourcecode text-[12px] text-rn-primary font-medium">
                              {typeof planData?.expected_after?.profile === 'object'
                                ? JSON.stringify(planData.expected_after.profile)
                                : String(planData?.expected_after?.profile || 'None')}
                            </td>
                          </tr>
                          <tr>
                            <td className="px-3 py-2 font-medium text-rn-ink">Permission Sets</td>
                            <td className="px-3 py-2 font-sourcecode text-[12px]">
                              {Array.isArray(planData?.before?.permission_sets)
                                ? planData.before.permission_sets.join(', ')
                                : planData?.before?.permission_sets
                                ? String(planData.before.permission_sets)
                                : 'None'}
                            </td>
                            <td className="px-3 py-2 font-sourcecode text-[12px] text-rn-primary font-medium">
                              {Array.isArray(planData?.expected_after?.permission_sets)
                                ? planData.expected_after.permission_sets.join(', ')
                                : planData?.expected_after?.permission_sets
                                ? String(planData.expected_after.permission_sets)
                                : 'None'}
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {Array.isArray(planData?.operations) && planData.operations.length > 0 ? (
                  <div className="overflow-x-auto">
                    <span className="text-[12px] font-medium uppercase tracking-wider text-rn-ink-variant block mb-2">
                      Planned Access Operations
                    </span>
                    <table className="w-full text-[13px] text-left border border-rn-border rounded-lg overflow-hidden">
                      <thead className="bg-rn-surface-muted text-[11px] font-medium uppercase text-rn-ink-variant border-b border-rn-border">
                        <tr>
                          <th className="px-3 py-2">#</th>
                          <th className="px-3 py-2">Operation</th>
                          <th className="px-3 py-2">Target User / PermSet</th>
                          <th className="px-3 py-2 text-right">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-rn-border">
                        {planData.operations.map((op, idx) => (
                          <tr key={idx} className="hover:bg-rn-surface-muted">
                            <td className="px-3 py-2 font-sourcecode text-[12px] text-rn-primary">{idx + 1}</td>
                            <td className="px-3 py-2 font-sourcecode text-[12px] text-rn-ink font-medium">{op.op}</td>
                            <td className="px-3 py-2 text-rn-ink">
                              {op.username_or_email || op.email || op.permission_set_name || op.target_user_id}
                            </td>
                            <td className="px-3 py-2 text-right">
                              <span
                                className={`text-[11px] font-medium uppercase px-2 py-0.5 rounded border ${
                                  op.status === 'completed'
                                    ? 'bg-rn-success-bg text-rn-success-text border-rn-success-border'
                                    : 'bg-rn-info-bg text-rn-info-text border-rn-info-border'
                                }`}
                              >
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
                    <table className="w-full text-[13px] text-left border border-rn-border rounded-lg overflow-hidden">
                      <thead className="bg-rn-surface-muted text-[11px] font-medium uppercase text-rn-ink-variant border-b border-rn-border">
                        <tr>
                          <th className="px-3 py-2">Step</th>
                          <th className="px-3 py-2">Target</th>
                          <th className="px-3 py-2">Action</th>
                          <th className="px-3 py-2">Object</th>
                          <th className="px-3 py-2 text-right">Risk Level</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-rn-border">
                        {planData.proposed_plan.map((step, idx) => (
                          <tr key={idx} className="hover:bg-rn-surface-muted">
                            <td className="px-3 py-2 font-sourcecode text-[12px] text-rn-primary">
                              {step.step_number || idx + 1}
                            </td>
                            <td className="px-3 py-2 font-medium text-rn-ink">{step.target_system}</td>
                            <td className="px-3 py-2 font-sourcecode text-[12px] text-rn-primary">{step.action}</td>
                            <td className="px-3 py-2 text-rn-ink">{step.object_name}</td>
                            <td className="px-3 py-2 text-right">
                              <span
                                className={`text-[11px] font-medium uppercase px-2 py-0.5 rounded border ${
                                  step.risk_level === 'HIGH'
                                    ? 'bg-rn-danger-bg text-rn-danger-text border-rn-danger-border'
                                    : step.risk_level === 'MEDIUM'
                                    ? 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border'
                                    : 'bg-rn-success-bg text-rn-success-text border-rn-success-border'
                                }`}
                              >
                                {step.risk_level}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="p-4 rounded-lg bg-rn-surface-muted border border-rn-border flex flex-col gap-1">
                    <p className="text-[12px] font-medium text-rn-ink-variant uppercase tracking-wider">
                      Execution Parameters
                    </p>
                    {briefParams.map((param, idx) => (
                      <p key={idx} className="text-[13px] text-rn-ink">
                        • {param.label}: {param.value}
                      </p>
                    ))}
                  </div>
                )}
              </div>

              {/* Golden KB & Federated Confluence Audit */}
              <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Library className="w-[18px] h-[18px] text-rn-ink" aria-hidden="true" />
                    <h2 className="text-[15px] font-semibold text-rn-ink">
                      Golden KB &amp; Federated Confluence Audit
                    </h2>
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                  <div className="p-3 rounded-lg bg-rn-surface-muted border border-rn-border">
                    <p className="text-[12px] font-medium text-rn-ink-variant uppercase">
                      Specialist Cluster
                    </p>
                    <p className="text-[13px] font-medium text-rn-ink mt-1 truncate">
                      {typeof ticket.clusterName === 'string'
                        ? ticket.clusterName
                        : planData?.cluster_name || 'Cluster 1: Identity & Access'}
                    </p>
                    <p className="text-[13px] text-rn-primary truncate">
                      {typeof specialistName === 'string' ? specialistName : 'IdentityAccessAgent'}
                    </p>
                  </div>

                  <div className="p-3 rounded-lg bg-rn-surface-muted border border-rn-border">
                    <p className="text-[12px] font-medium text-rn-ink-variant uppercase">
                      Canonical Twin Ticket
                    </p>
                    <p className="text-[13px] font-medium text-rn-ink mt-1">
                      {planData?.twin_ticket_id ? String(planData.twin_ticket_id) : 'None linked'}
                    </p>
                    <p className="text-[13px] text-rn-ink-variant">RAG Hybrid Pattern Match</p>
                  </div>

                  <div className="p-3 rounded-lg bg-rn-surface-muted border border-rn-border">
                    <p className="text-[12px] font-medium text-rn-ink-variant uppercase">
                      Confluence Runbook SOP
                    </p>
                    <p className="text-[13px] font-medium text-rn-primary mt-1 truncate">
                      {planData?.sop_playbook_ref ? String(planData.sop_playbook_ref) : 'No SOP linked'}
                    </p>
                    {planData?.sop_url || planData?.confluence_url ? (
                      <a
                        href={planData.sop_url || planData.confluence_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-[12px] text-rn-primary hover:underline inline-flex items-center gap-1"
                      >
                        <span>Open Confluence</span>
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    ) : (
                      <p className="text-[13px] text-rn-ink-variant">Fetched on demand</p>
                    )}
                  </div>
                </div>

                <div className="p-3 rounded-lg bg-rn-surface-muted border border-rn-border">
                  <p className="text-[13px] text-rn-ink-variant">
                    <strong className="font-medium text-rn-ink">Zero-Copy Guarantee:</strong> Confluence SOPs &amp; repositories are fetched on-demand via MCP into ephemeral RAM and purged upon session completion.
                  </p>
                </div>
              </div>

              {/* Audit Inspection & Reasoning Trail */}
              <WorkspaceAuditCard
                liveRun={liveRun}
                planData={planData}
                executionError={executionError}
                ticket={ticket}
                specialistName={specialistName}
              />
            </>
          )}
        </div>

        {/* Right 4 Columns */}
        <div className="lg:col-span-4 flex flex-col gap-4">
          {isCodeEngineeringTicket ? (
            <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <GitPullRequest className="w-[18px] h-[18px] text-rn-ink" aria-hidden="true" />
                  <h2 className="text-[15px] font-semibold text-rn-ink">GitHub Integration</h2>
                </div>
                <span className="px-2 py-0.5 rounded-[6px] text-[12px] font-medium bg-rn-primary-container text-rn-on-primary-container border border-rn-primary-border">
                  Cluster 6
                </span>
              </div>

              <div className="flex items-center justify-between py-1.5 border-b border-rn-border">
                <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">Repository</span>
                <code className="font-sourcecode text-[12px] text-rn-primary truncate max-w-[180px]">
                  {codeTask?.repository_name || ticket?.repositoryName || 'Mapped Repository'}
                </code>
              </div>
              <div className="flex items-center justify-between py-1.5 border-b border-rn-border">
                <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">Branch</span>
                <code className="font-sourcecode text-[12px] text-rn-ink truncate max-w-[180px]">
                  {codeTask?.branch || 'feature/AMS-code-fix'}
                </code>
              </div>
              <div className="flex items-center justify-between py-1.5 border-b border-rn-border">
                <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">PR Status</span>
                <span className="px-2 py-0.5 rounded-[6px] text-[12px] font-medium bg-rn-primary-container text-rn-on-primary-container border border-rn-primary-border">
                  {codeTask?.pr_number
                    ? `#${codeTask.pr_number} (${typeof codeTask?.pr_status === 'string' ? codeTask.pr_status : 'open'})`
                    : 'Pending Sandbox'}
                </span>
              </div>
              <div className="flex items-center justify-between py-1.5">
                <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">Commit SHA</span>
                <code className="font-sourcecode text-[12px] text-rn-ink">
                  {codeTask?.commit_sha ? codeTask.commit_sha.slice(0, 7) : 'Pending'}
                </code>
              </div>

              {codeTask?.pr_url ? (
                <a
                  href={codeTask.pr_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="w-full py-2 px-4 rounded-lg bg-rn-primary text-white text-[13px] font-medium flex items-center justify-center gap-2 hover:bg-rn-primary-hover cursor-pointer"
                >
                  <span>Open PR on GitHub</span>
                  <ExternalLink className="w-4 h-4" />
                </a>
              ) : (
                <div className="p-2.5 rounded-lg bg-rn-surface-muted border border-rn-border text-center">
                  <span className="text-[13px] text-rn-ink-variant">PR created after sandbox pass</span>
                </div>
              )}
            </div>
          ) : (
            <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-3">
              <div className="flex items-center gap-2">
                <Cloud className="w-[18px] h-[18px] text-rn-ink" aria-hidden="true" />
                <h2 className="text-[15px] font-semibold text-rn-ink">Salesforce Integration</h2>
              </div>

              <div className="flex items-center justify-between py-1.5 border-b border-rn-border">
                <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">
                  Salesforce Org
                </span>
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[6px] bg-rn-success-bg text-rn-success-text border border-rn-success-border text-[12px] font-medium">
                  <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                  Connected
                </span>
              </div>

              <div className="flex items-center justify-between py-1.5 border-b border-rn-border">
                <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">
                  {String(liveRun?.salesforce_id || '').startsWith('001')
                    ? 'Account Record ID'
                    : String(liveRun?.salesforce_id || '').startsWith('00Q')
                    ? 'Lead Record ID'
                    : String(liveRun?.salesforce_id || '').startsWith('01I') ||
                      String(liveRun?.salesforce_id || '').startsWith('a0')
                    ? 'Custom Object ID'
                    : 'Salesforce Record ID'}
                </span>
                <span className="text-[12px] font-medium text-rn-primary font-sourcecode">
                  {isResolved
                    ? String(liveRun?.salesforce_id || ticket.sfdcCaseId || 'Synced')
                    : 'Pending Execution'}
                </span>
              </div>

              <div className="flex items-center justify-between py-1.5">
                <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">Status</span>
                <span
                  className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-[6px] text-[12px] font-medium border ${
                    isResolved
                      ? 'bg-rn-success-bg text-rn-success-text border-rn-success-border'
                      : 'bg-rn-primary-container text-rn-on-primary-container border-rn-primary-border'
                  }`}
                >
                  {isResolved ? (
                    <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                  ) : (
                    <Clock className="w-3.5 h-3.5" aria-hidden="true" />
                  )}
                  {isResolved ? 'Synced to Salesforce' : 'Pending Execution'}
                </span>
              </div>

              {(() => {
                const recordId = liveRun?.salesforce_id || ticket.sfdcCaseId || '';
                const rawSfUrl = liveRun?.salesforce_url || ticket.sfdcUrl || '';
                const finalSfUrl = formatSalesforceUrl(
                  recordId,
                  rawSfUrl,
                  liveRun?.salesforce_instance_url
                );
                const hasVerifiedLink =
                  isResolved && finalSfUrl && !finalSfUrl.includes('/lightning/o/Case/home');

                if (!hasVerifiedLink) {
                  return (
                    <div className="p-2.5 rounded-lg bg-rn-surface-muted border border-rn-border text-center">
                      <span className="text-[13px] text-rn-ink-variant">
                        No verified Salesforce link
                      </span>
                    </div>
                  );
                }

                return (
                  <a
                    href={finalSfUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="w-full py-2 px-4 rounded-lg bg-rn-primary text-white text-[13px] font-medium flex items-center justify-center gap-2 hover:bg-rn-primary-hover cursor-pointer"
                  >
                    <span>Open in Salesforce</span>
                    <ExternalLink className="w-4 h-4" />
                  </a>
                );
              })()}
            </div>
          )}

          {/* Jira Incident Info */}
          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-2">
            <div className="flex items-center gap-2 mb-1">
              <ClipboardList className="w-[18px] h-[18px] text-rn-ink" aria-hidden="true" />
              <h2 className="text-[15px] font-semibold text-rn-ink">Jira Incident Info</h2>
            </div>

            <div className="flex items-center justify-between py-1.5 border-b border-rn-border">
              <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">Key</span>
              <span className="font-sourcecode text-[12px] font-medium text-rn-primary">
                {String(ticket.id || '')}
              </span>
            </div>

            <div className="flex items-center justify-between py-1.5 border-b border-rn-border">
              <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">Reporter</span>
              <span className="text-[13px] font-medium text-rn-ink">
                {typeof ticket.reporter === 'object'
                  ? ticket.reporter?.displayName || 'Manya Vishwakarma'
                  : String(ticket.reporter || 'Manya Vishwakarma')}
              </span>
            </div>

            <div className="flex items-center justify-between py-1.5 border-b border-rn-border">
              <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">Target Org</span>
              <span className="text-[13px] font-medium text-rn-ink">
                {ticket?.salesforce_org || 'Connected Salesforce Org'}
              </span>
            </div>

            <div className="flex items-center justify-between py-1.5 border-b border-rn-border">
              <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">Priority</span>
              <span className="text-[13px] font-medium text-rn-ink">
                {String(ticket.severity || 'Medium')}
              </span>
            </div>

            <div className="flex items-center justify-between py-1.5">
              <span className="text-[12px] font-medium text-rn-ink-secondary uppercase">Status</span>
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[6px] bg-rn-primary-container text-rn-on-primary-container border border-rn-primary-border text-[12px] font-medium">
                <Inbox className="w-3.5 h-3.5" aria-hidden="true" />
                {isResolved ? 'Resolved' : isPendingApproval ? 'Pending Approval' : ticket.status || 'In Progress'}
              </span>
            </div>
          </div>

          {/* Jira Requirement Payload */}
          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-2">
            <div className="flex items-center gap-2">
              <FileText className="w-[18px] h-[18px] text-rn-ink" aria-hidden="true" />
              <h2 className="text-[15px] font-semibold text-rn-ink">Jira Requirement Payload</h2>
            </div>
            <blockquote className="p-4 rounded-lg bg-rn-surface-muted border border-rn-border text-[13px] text-rn-ink leading-[18px]">
              &quot;
              {typeof ticket.summary === 'string'
                ? ticket.summary
                : typeof ticket.title === 'string'
                ? ticket.title
                : JSON.stringify(ticket.summary || '')}
              &quot;
            </blockquote>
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
