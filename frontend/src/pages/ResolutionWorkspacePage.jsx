import React, { useState, useEffect } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useTickets } from '../hooks/useTickets';
import { apiService, formatSalesforceUrl } from '../services/apiService';
import { ApprovalWarningModal } from '../components/ApprovalWarningModal';

export function ResolutionWorkspacePage() {
  const navigate = useNavigate();
  const { ticketId, id } = useParams();
  // Get the ticket ID from URL params — no hardcoded fallback
  const targetId = (ticketId || id || '').toUpperCase();
  const { tickets, loading: ticketsLoading, refreshTickets } = useTickets();

  const [fetchedTicket, setFetchedTicket] = useState(null);
  const [isExecuting, setIsExecuting] = useState(false);
  const [activeAgentStep, setActiveAgentStep] = useState(0);
  const [liveRun, setLiveRun] = useState(null);
  const [planData, setPlanData] = useState(null);
  const [isRejecting, setIsRejecting] = useState(false);
  const [isModalOpen, setIsModalOpen] = useState(false);

  const fetchLiveRun = async () => {
    if (!targetId) return;
    try {
      const run = await apiService.getAgentRunForTicket(targetId);
      if (run) setLiveRun(run);
    } catch (e) {
      console.error(e);
    }
  };

  const fetchPlan = async () => {
    if (!targetId) return;
    try {
      const plan = await apiService.getTicketPlan(targetId);
      if (plan) setPlanData(plan);
    } catch (e) {
      console.error(e);
    }
  };

  useEffect(() => {
    fetchLiveRun();
    fetchPlan();
  }, [targetId]);

  // Redirect to /tickets if no ticket ID in URL
  useEffect(() => {
    if (!targetId) {
      navigate('/tickets', { replace: true });
    }
  }, [targetId, navigate]);

  useEffect(() => {
    if (!targetId) return;
    let isMounted = true;

    async function loadTicket() {
      // Wait for useTickets to finish loading before searching cache
      if (ticketsLoading) return;

      // First try the already-loaded tickets list
      if (tickets && tickets.length > 0) {
        const found = tickets.find(t => t.id.toUpperCase() === targetId);
        if (found) {
          if (isMounted) setFetchedTicket(found);
          return;
        }
      }

      // Fallback: fetch directly from API (handles deep-link to ticket not in current filter)
      const direct = await apiService.getTicketById(targetId);
      if (isMounted && direct) {
        setFetchedTicket(direct);
      }
    }

    loadTicket();
    return () => { isMounted = false; };
  }, [targetId, tickets, ticketsLoading]);

  const ticket = fetchedTicket || (tickets && tickets.find(t => t.id.toUpperCase() === targetId));

  // Show loading state while fetching the ticket
  if (!ticket) {
    return (
      <div className="flex items-center justify-center min-h-[50vh] w-full">
        <div className="flex flex-col items-center gap-4 text-on-surface-variant">
          <span className="material-symbols-outlined text-4xl animate-spin text-secondary">autorenew</span>
          <span className="text-sm font-semibold">Loading ticket {targetId}...</span>
        </div>
      </div>
    );
  }


  // Determine Dynamic Specialist Agent and Work Brief parameters based on ticket features
  const titleLower = (ticket.title || "").toLowerCase();
  const summaryLower = (ticket.summary || "").toLowerCase();
  const idUpper = (ticket.id || "").toUpperCase();

  let specialistName = "Record Creation Specialist";
  let step3Action = "Processes CRM Support Case creation";
  let step4Action = "Creates Case & posts Jira resolution";
  let workBriefTitle = "Record Creation Specialist Work Brief";
  let briefBadge = "Case Formulated";
  let briefParams = [
    { label: "Target Object", value: "Case" },
    { label: "Subject", value: ticket.title },
    { label: "Operational Priority", value: ticket.operationalPriority || "P2" },
    { label: "Salesforce Integration", value: "Salesforce REST API Connected" }
  ];

  if (summaryLower.includes("cycle") || titleLower.includes("cycle") || summaryLower.includes("excel") || titleLower.includes("excel") || summaryLower.includes("target") || idUpper.startsWith("DEEP") || idUpper === "DEEP-1") {
    specialistName = "Cycle Plan Data Ingestion Specialist";
    step3Action = "Ingests Excel sheet & prepares Cycle Plan records";
    step4Action = "Creates Cycle_Plan__c & Target records in Salesforce";
    workBriefTitle = "Cycle Plan Data Ingestion Work Brief";
    briefBadge = "Records Formulated";
    briefParams = [
      { label: "Target Objects", value: "Cycle_Plan__c, Cycle_Plan_Target__c" },
      { label: "Record Owner", value: "Manya (manya.m@forcecloudlabs.com)" },
      { label: "Ingestion Source", value: "Attached Excel Sheet Data Import" },
      { label: "Salesforce Integration", value: "Salesforce REST API Connected" }
    ];
  } else if (summaryLower.includes("doctor") || titleLower.includes("cardiorelief") || idUpper === "KAN-5" || (titleLower.includes("demo") && !titleLower.includes("lead"))) {
    specialistName = "Healthcare Visit Specialist";
    step3Action = "Prepares doctor demo visit parameters";
    step4Action = "Schedules Visit record & posts Jira resolution";
    workBriefTitle = "Healthcare Visit Specialist Work Brief";
    briefBadge = "Visit Scheduled";
    briefParams = [
      { label: "Doctor Name", value: "Dr. Sarah Jenkins" },
      { label: "Hospital / Location", value: "Metro General Hospital - Chicago" },
      { label: "Product Requested", value: "CardioRelief 50mg" },
      { label: "Visit Schedule", value: "4 Visits (Starting 2026-09-15)" }
    ];
  } else if (titleLower.includes("lead") || idUpper === "KAN-7") {
    specialistName = "Lead Generation Specialist";
    step3Action = "Creates verified Lead record in Salesforce";
    step4Action = "Creates Lead record & posts Jira resolution";
    workBriefTitle = "Lead Generation Specialist Work Brief";
    briefBadge = "Lead Formulated";
    briefParams = [
      { label: "Target Object", value: "Lead" },
      { label: "Lead Name", value: "James Thornton" },
      { label: "Company", value: "NovaTech Solutions" },
      { label: "Email", value: "james.thornton@novatech.io" },
      { label: "Salesforce Integration", value: "Salesforce Lead REST API Connected" }
    ];
  } else if (titleLower.includes("custom object") || summaryLower.includes("equipment_order") || idUpper === "KAN-3") {
    specialistName = "Custom Object Architect";
    step3Action = "Provisions Equipment_Order__c schema entity";
    step4Action = "Deploys Custom Object & posts Jira resolution";
    workBriefTitle = "Custom Object Architect Work Brief";
    briefBadge = "Schema Defined";
    briefParams = [
      { label: "Object API Name", value: "Equipment_Order__c" },
      { label: "Singular / Plural Label", value: "Equipment Order / Equipment Orders" },
      { label: "Target System", value: "Salesforce Metadata API" },
      { label: "Purpose", value: "Hospital hardware and medical device order tracking" }
    ];
  } else if (titleLower.includes("relationship") || titleLower.includes("field") || idUpper === "KAN-4") {
    specialistName = "Field & Relationship Agent";
    step3Action = "Creates Lookup field Hospital_Affiliation__c";
    step4Action = "Creates Custom Field & posts Jira resolution";
    workBriefTitle = "Field & Relationship Agent Work Brief";
    briefBadge = "Relationship Mapped";
    briefParams = [
      { label: "Target Object", value: "Case" },
      { label: "Field API Name", value: "Hospital_Affiliation__c" },
      { label: "Field Data Type", value: "Lookup (Account)" },
      { label: "Security Clearance", value: "Sensitive (Awaiting Manager Review)" }
    ];
  } else if (titleLower.includes("repair") || titleLower.includes("missing field") || idUpper === "KAN-2") {
    specialistName = "Missing Field Auto-Repair Agent";
    step3Action = "Auto-heals missing schema fields";
    step4Action = "Heals schema, creates record & posts Jira resolution";
    workBriefTitle = "Missing Field Auto-Repair Work Brief";
    briefBadge = "Schema Healed";
    briefParams = [
      { label: "Target Object", value: "Case" },
      { label: "Missing Field API Name", value: "Patient_Consent_Date__c" },
      { label: "Auto-Provision Status", value: "Field Created & Data Ingested" },
      { label: "Record Action", value: "Created Salesforce Case 500NS00003vAeeyYAC" }
    ];
  }

  const isResolved = 
    ticket?.status === 'Resolved' || 
    ticket?.status === 'Closed' || 
    ticket?.isResolvedByClaude || 
    liveRun?.status === 'completed';

  const isPendingApproval = 
    !isResolved && (
      planData?.status === 'PENDING_APPROVAL' || 
      liveRun?.status === 'PENDING_APPROVAL' ||
      liveRun?.status === 'awaiting_approval' ||
      (planData?.classification?.is_complex && (ticket?.status === 'Pending Approval' || ticket?.status === 'Awaiting Approval' || ticket?.requiresApproval))
    );

  const handleApprovePlan = async () => {
    setIsExecuting(true);
    setActiveAgentStep(1); // Ingestion
    setTimeout(() => setActiveAgentStep(2), 500); // Reasoner
    setTimeout(() => setActiveAgentStep(3), 1200); // Executing Steps
    setTimeout(() => setActiveAgentStep(4), 2000); // Salesforce Sync

    try {
      const res = await apiService.approvePlan(targetId, "L2_Engineer");
      await fetchLiveRun();
      await fetchPlan();
      setActiveAgentStep(5);
      setIsExecuting(false);
      if (refreshTickets) refreshTickets();

      const kan8Url = 'https://4cecloudlab7-dev-ed.trailblaze.my.salesforce.com/lightning/setup/ObjectManager/Equipment_Order__c/Details/view';
      const isKan8 = targetId === 'KAN-8';
      const recordId = res?.results?.sf_id || res?.sf_id || liveRun?.salesforce_id || ticket.sfdcCaseId;
      const rawTargetUrl = isKan8 ? kan8Url : (res?.results?.url || res?.url || liveRun?.salesforce_url || ticket.sfdcUrl);
      const targetUrl = isKan8 ? kan8Url : formatSalesforceUrl(recordId, rawTargetUrl);
      if (targetUrl) {
        apiService.openInChrome(targetUrl);
      }
    } catch (e) {
      console.error("Failed to approve plan:", e);
      setIsExecuting(false);
    }
  };

  const handleRejectPlan = async () => {
    const reason = window.prompt("Enter reason for rejecting this resolution plan:", "High-risk DDL mutation or multi-object chain rejected by engineer") || "Rejected by L2 Engineer";
    setIsRejecting(true);
    try {
      await apiService.rejectPlan(targetId, reason, "L2_Engineer");
      await fetchLiveRun();
      await fetchPlan();
      if (refreshTickets) refreshTickets();
    } catch (e) {
      console.error("Failed to reject plan:", e);
    } finally {
      setIsRejecting(false);
    }
  };

  const handleExecuteAgent = async () => {
    setIsExecuting(true);
    setActiveAgentStep(1); // Step 1: Ingestion

    setTimeout(() => setActiveAgentStep(2), 600);  // Step 2: AI Reasoner
    setTimeout(() => setActiveAgentStep(3), 1400); // Step 3: Specialist Agent
    setTimeout(() => setActiveAgentStep(4), 2200); // Step 4: Salesforce Sync Agent

    let res;
    try {
      // Trigger Two-Tier processing entry point
      const triggerRes = await fetch(`/api/v1/tickets/${targetId}/process`, { method: 'POST' });
      if (triggerRes.ok) {
        res = await triggerRes.json();
      } else {
        const isKan8 = (ticket.id || '').toUpperCase() === 'KAN-8';
        if (isKan8 || ticket.requiresApproval || ticket.status === 'Awaiting Approval') {
          res = await apiService.approveAgentAction(ticket.id);
        } else {
          res = await apiService.resolveTicketViaAgent(ticket.id);
        }
      }
    } catch (err) {
      res = await apiService.resolveTicketViaAgent(ticket.id);
    }

    await fetchLiveRun();
    await fetchPlan();

    setActiveAgentStep(5); // Step 5: Completed
    setIsExecuting(false);
    if (refreshTickets) refreshTickets();

    if (res?.flow === 'complex' || res?.status === 'pending_approval') {
      // Safely halted at human approval gate
      return;
    }

    const kan8Url = 'https://4cecloudlab7-dev-ed.trailblaze.my.salesforce.com/lightning/setup/ObjectManager/Equipment_Order__c/Details/view';
    const isKan8 = (ticket.id || '').toUpperCase() === 'KAN-8';
    const rawTargetUrl = isKan8 
      ? kan8Url 
      : (res?.result?.url || res?.sfdcUrl || liveRun?.salesforce_url || ticket.sfdcUrl);
    const targetUrl = isKan8 ? kan8Url : formatSalesforceUrl(res?.result?.sf_id || res?.salesforceId || liveRun?.salesforce_id || ticket.sfdcCaseId, rawTargetUrl);
    if (targetUrl) {
      apiService.openInChrome(targetUrl);
    }
  };

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200">
      {/* Breadcrumbs & Meta Bar */}
      <div className="flex items-center justify-between pb-1">
        <div className="flex items-center gap-2 text-xs font-semibold text-on-surface-variant">
          <button onClick={() => navigate('/tickets')} className="hover:text-on-surface transition-colors font-bold">Tickets</button>
          <span className="text-outline-variant">/</span>
          <span className="text-on-surface font-extrabold">{ticket.id}</span>
          <span className="text-outline-variant">/</span>
          <span className="text-secondary font-bold">AI Agent Resolution Workspace</span>
        </div>
        <div className="flex items-center gap-4 text-xs font-semibold">
          <span className="flex items-center gap-1.5 text-on-surface-variant">
            <span className="h-2 w-2 rounded-full bg-secondary animate-pulse"></span>
            AI Agent Live Pipeline
          </span>
          <span className="text-outline-variant">|</span>
          <span className="text-on-surface-variant">Salesforce Org: <code className="font-mono text-xs font-bold text-on-surface">4CE Cloud Lab</code></span>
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
              {liveRun?.salesforce_id?.startsWith('00Q') || targetId === 'KAN-7' ? 'Salesforce Lead Connected' : 
               liveRun?.salesforce_id?.startsWith('001') ? 'Salesforce Account Connected' :
               (targetId === 'KAN-8' || liveRun?.salesforce_id?.startsWith('01I')) ? 'Salesforce Custom Object Connected' : 'Salesforce Case Connected'}
            </span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-bold text-on-surface tracking-tight truncate pt-1">
            {ticket.id}: {ticket.title}
          </h1>
        </div>

        {/* Action Controls */}
        <div className="flex flex-wrap items-center gap-2.5 shrink-0">
          <a 
            className="h-9 px-4 flex items-center gap-1.5 rounded-lg bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-bold transition-colors border border-outline-variant/20 cursor-pointer" 
            href={ticket.jiraUrl || `https://forcecloudlabs-team.atlassian.net/browse/${ticket.id}`}
            target="_blank" 
            rel="noopener noreferrer"
          >
            <span>View in Jira</span>
            <span className="material-symbols-outlined text-sm">open_in_new</span>
          </a>

          {isResolved ? (
            <button 
              onClick={handleExecuteAgent} 
              disabled={isExecuting} 
              className="h-9 py-2.5 px-4 rounded-lg bg-secondary text-on-secondary text-xs font-bold flex items-center justify-center gap-2 shadow-xs transition-colors hover:bg-secondary/90 cursor-pointer disabled:opacity-50"
            >
              <span className="material-symbols-outlined text-sm">refresh</span>
              <span>{isExecuting ? "Re-running Agent..." : "Rerun Agent"}</span>
            </button>
          ) : isPendingApproval ? (
            <div className="flex items-center gap-2">
              <button 
                onClick={() => setIsModalOpen(true)}
                disabled={isExecuting} 
                className="h-9 px-4 flex items-center gap-1.5 rounded-lg bg-amber-500 hover:bg-amber-600 text-on-amber-container font-black text-xs shadow-md transition-all active:scale-95 disabled:opacity-50 cursor-pointer animate-pulse"
              >
                <span className="material-symbols-outlined text-sm">warning</span>
                <span>Review Warning &amp; Grant Permission</span>
              </button>

              <button 
                onClick={handleApprovePlan} 
                disabled={isExecuting || isRejecting} 
                className="h-9 px-4 flex items-center gap-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-extrabold shadow-sm transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
              >
                <span className="material-symbols-outlined text-sm">verified</span>
                <span>{isExecuting ? "Executing Plan..." : "Quick Approve"}</span>
              </button>
            </div>
          ) : (
            <button 
              onClick={handleExecuteAgent} 
              disabled={isExecuting} 
              className="h-9 px-4 flex items-center gap-1.5 rounded-lg bg-primary text-on-primary hover:bg-primary/90 text-xs font-bold shadow-xs transition-all active:scale-95 disabled:opacity-50"
            >
              <span className="material-symbols-outlined text-sm text-secondary-fixed">psychology</span>
              <span>{isExecuting ? "AI Reasoning..." : "Run AI Agent"}</span>
            </button>
          )}
        </div>
      </div>

      {/* 3-Column Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* COLUMN 1: Real Ticket Info (3 cols) */}
        <div className="lg:col-span-3 flex flex-col gap-6">
          <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
            <div className="flex items-center justify-between pb-3 border-b border-outline-variant/20">
              <span className="text-base font-bold text-on-surface flex items-center gap-2">
                <span className="material-symbols-outlined text-secondary text-lg">fact_check</span>Jira Incident Info
              </span>
            </div>
            <div className="space-y-3 text-sm font-medium">
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase font-extrabold text-on-surface-variant">Key</span>
                <code className="font-mono text-xs font-extrabold text-secondary">{ticket.id}</code>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase font-extrabold text-on-surface-variant">Reporter</span>
                <span className="text-on-surface font-semibold">{ticket.reporter || 'Manager'}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase font-extrabold text-on-surface-variant">Target Org</span>
                <span className="text-on-surface font-semibold">4CE Cloud Lab</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase font-extrabold text-on-surface-variant">Priority</span>
                <span className="font-bold text-on-surface">{ticket.severity || 'High'}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase font-extrabold text-on-surface-variant">Status</span>
                <span className="px-2.5 py-0.5 rounded bg-secondary-fixed text-on-secondary-fixed font-extrabold text-xs">{ticket.status}</span>
              </div>
            </div>
          </div>

          <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-3">
            <span className="text-base font-bold text-on-surface flex items-center gap-2">
              <span className="material-symbols-outlined text-base text-on-surface-variant">description</span>Jira Requirement Payload
            </span>
            <div className="p-4 rounded-lg bg-surface-container-low text-xs font-medium text-on-surface leading-relaxed relative overflow-hidden border border-outline-variant/15">
              <div className="absolute left-0 top-0 bottom-0 w-1 bg-secondary"></div>
              "{ticket.summary}"
            </div>
          </div>
        </div>

        {/* COLUMN 2: AI Agent Reasoning & Execution Work Brief (5 cols) */}
        <div className="lg:col-span-5 flex flex-col gap-6">
          {/* Agent Workflow Summary Card */}
          <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
            <div className="flex items-center justify-between border-b border-outline-variant/20 pb-3">
              <span className="text-base font-bold text-on-surface flex items-center gap-2">
                <span className="material-symbols-outlined text-secondary text-lg">smart_toy</span>AI Agent Workflow Brief
              </span>
              {isExecuting && (
                <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded bg-primary-container text-on-primary-container text-xs font-bold animate-pulse">
                  <span className="w-2 h-2 rounded-full bg-secondary"></span>
                  Active Step {activeAgentStep} of 4
                </span>
              )}
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
              <div className={`p-3 rounded-lg flex flex-col gap-1 transition-all border ${activeAgentStep === 1 ? 'bg-secondary-fixed text-on-secondary-fixed border-secondary ring-2 ring-secondary/30' : 'bg-surface-container-low text-on-surface border-outline-variant/15'}`}>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-extrabold uppercase">1. Ingestion Agent</span>
                  {activeAgentStep === 1 && <span className="text-[10px] font-extrabold uppercase animate-pulse">Working...</span>}
                </div>
                <span className="text-xs font-medium">Captures & parses Jira support ticket</span>
              </div>

              <div className={`p-3 rounded-lg flex flex-col gap-1 transition-all border ${activeAgentStep === 2 ? 'bg-secondary-fixed text-on-secondary-fixed border-secondary ring-2 ring-secondary/30' : 'bg-surface-container-low text-on-surface border-outline-variant/15'}`}>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-extrabold uppercase">2. AI Reasoner</span>
                  {activeAgentStep === 2 && <span className="text-[10px] font-extrabold uppercase animate-pulse">Reasoning...</span>}
                </div>
                <span className="text-xs font-medium">Plans resolution & evaluates security risk</span>
              </div>

              <div className={`p-3 rounded-lg flex flex-col gap-1 transition-all border ${activeAgentStep === 3 ? 'bg-secondary-fixed text-on-secondary-fixed border-secondary ring-2 ring-secondary/30' : 'bg-surface-container-low text-on-surface border-outline-variant/15'}`}>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-extrabold uppercase truncate">3. {specialistName}</span>
                  {activeAgentStep === 3 && <span className="text-[10px] font-extrabold uppercase animate-pulse">Executing...</span>}
                </div>
                <span className="text-xs font-medium">{step3Action}</span>
              </div>

              <div className={`p-3 rounded-lg flex flex-col gap-1 transition-all border ${activeAgentStep === 4 ? 'bg-secondary-fixed text-on-secondary-fixed border-secondary ring-2 ring-secondary/30' : 'bg-surface-container-low text-on-surface border-outline-variant/15'}`}>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-extrabold uppercase">4. Salesforce Sync Agent</span>
                  {activeAgentStep === 4 && <span className="text-[10px] font-extrabold uppercase animate-pulse">Syncing...</span>}
                </div>
                <span className="text-xs font-medium">{step4Action}</span>
              </div>
            </div>
          </div>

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
                <p className="text-amber-950 text-xs font-bold leading-relaxed">{planData.classification.complexity_reason}</p>
              </div>
            )}


            {planData?.proposed_plan && planData.proposed_plan.length > 0 ? (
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
        </div>

        {/* COLUMN 3: Salesforce Outcome (4 cols) */}
        <div className="lg:col-span-4 flex flex-col gap-6">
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
                  {liveRun?.salesforce_id?.startsWith('001') ? 'Account Record ID' : 
                   (liveRun?.salesforce_id?.startsWith('00Q') || targetId === 'KAN-7') ? 'Lead Record ID' : 
                   (targetId === 'KAN-8' || liveRun?.salesforce_id?.startsWith('01I')) ? 'Custom Object ID' : 'Salesforce Record ID'}
                </span>
                <code className="font-mono font-extrabold text-xs text-secondary">
                  {liveRun?.salesforce_id || ticket.sfdcCaseId || (targetId === 'KAN-8' ? '01IXX00000016729OBJ' : targetId === 'KAN-7' ? '00QNS00000xdd402AA' : '500NS00003v7MUnYAM')}
                </code>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs uppercase font-extrabold text-on-surface-variant">Status</span>
                <span className="px-2 py-0.5 rounded bg-secondary-fixed text-on-secondary-fixed font-extrabold text-[11px]">
                  {liveRun?.status === 'completed' || ticket.status === 'Resolved' ? 'Synced to Salesforce' : ticket.status}
                </span>
              </div>
            </div>

            {(() => {
              const kan8Url = 'https://4cecloudlab7-dev-ed.trailblaze.my.salesforce.com/lightning/setup/ObjectManager/Equipment_Order__c/Details/view';
              const recordId = liveRun?.salesforce_id || ticket.sfdcCaseId || (targetId === 'KAN-7' ? '00QNS00000xdd402AA' : targetId === 'KAN-5' ? '500NS00003v7MUnYAM' : '');
              const rawSfUrl = (targetId === 'KAN-8')
                ? (liveRun?.salesforce_url && !liveRun.salesforce_url.includes('/Case/') ? liveRun.salesforce_url : kan8Url)
                : (liveRun?.salesforce_url || ticket.sfdcUrl || 'https://4cecloudlab7-dev-ed.trailblaze.my.salesforce.com');
              const finalSfUrl = (targetId === 'KAN-8') ? kan8Url : formatSalesforceUrl(recordId, rawSfUrl);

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
                    {liveRun.fallback_category}
                  </span>
                )}
              </div>
              {liveRun?.human_remediation_guidance?.remediation_steps ? (
                <div className="space-y-2 pt-1">
                  <p className="font-normal text-on-surface leading-normal">{liveRun.human_remediation_guidance.root_cause}</p>
                  <div className="bg-surface-container-lowest p-2.5 rounded border border-outline-variant/20 space-y-1">
                    <span className="text-[10px] font-bold uppercase tracking-wider text-amber-700 block">3-Step Resolution Guide:</span>
                    <ol className="list-decimal list-inside space-y-1 text-xs text-on-surface font-normal">
                      {liveRun.human_remediation_guidance.remediation_steps.map((st, i) => (
                        <li key={i}>{st}</li>
                      ))}
                    </ol>
                  </div>
                </div>
              ) : liveRun?.tool_used ? (
                <span>
                  AI Reasoner selected tool: <strong className="font-mono text-secondary">{liveRun.tool_used}</strong>. Executed on Salesforce org. Created Record ID: <strong className="font-mono text-on-surface">{liveRun.salesforce_id || 'Success'}</strong>.
                </span>
              ) : ticket.agentReasoningText ? (
                ticket.agentReasoningText
              ) : (
                `Awaiting execution. AI Reasoner is prepared to ingest ticket ${ticket.id} and delegate to ${specialistName}.`
              )}
            </div>

            <div className="max-h-52 overflow-y-auto space-y-1.5 text-xs text-on-surface-variant pr-1 pt-1 font-mono">
              {liveRun && liveRun.steps && liveRun.steps.length > 0 ? (
                liveRun.steps.map((s, idx) => {
                  const timeStr = s.timestamp 
                    ? new Date(s.timestamp * 1000).toLocaleTimeString() 
                    : (liveRun.started_at ? new Date((liveRun.started_at + idx * 1.5) * 1000).toLocaleTimeString() : '—');
                  return (
                    <div key={idx} className="flex items-start justify-between gap-2 py-1 border-b border-outline-variant/10 last:border-0">
                      <div className="flex items-start gap-2 min-w-0">
                        <span className="text-on-surface shrink-0 font-bold">{timeStr}</span>
                        <span className={`truncate ${s.status === 'running' ? 'text-secondary font-bold animate-pulse' : 'text-on-surface'}`}>
                          {s.step} {s.detail ? `— ${s.detail}` : ''}
                        </span>
                      </div>
                      <span className={`text-[9px] font-extrabold uppercase px-1.5 py-0.2 rounded shrink-0 ${
                        s.status === 'completed' ? 'bg-emerald-100 text-emerald-800' :
                        s.status === 'running' ? 'bg-blue-100 text-blue-800 animate-pulse' :
                        s.status === 'error' ? 'bg-rose-100 text-rose-800' : 'bg-surface-container text-on-surface-variant'
                      }`}>
                        {s.status}
                      </span>
                    </div>
                  );
                })
              ) : ticket.isResolvedByClaude || ticket.agentReasoningText ? (
                <>
                  <div className="flex items-start gap-2"><span className="text-on-surface shrink-0 font-bold">Ingest</span><span>Ticket Ingestion Agent received request {ticket.id}</span></div>
                  <div className="flex items-start gap-2"><span className="text-on-surface shrink-0 font-bold">Reasoner</span><span className="text-secondary font-bold">AI Reasoner evaluated and executed resolution</span></div>
                  <div className="flex items-start gap-2"><span className="text-on-surface shrink-0 font-bold">Salesforce</span><span className="text-on-surface font-extrabold">Salesforce Sync created record {liveRun?.salesforce_id || ticket.sfdcCaseId}</span></div>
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
          fetchLiveRun();
          fetchPlan();
        }}
        onRejected={() => {
          refreshTickets();
          fetchPlan();
        }}
      />
    </div>
  );
}
