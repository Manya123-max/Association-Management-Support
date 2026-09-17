import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useTickets } from '../hooks/useTickets';

const BACKEND_API_URL = typeof window !== 'undefined' && (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1')
  ? `http://${window.location.hostname}:8000/api/v1`
  : 'http://localhost:8000/api/v1';

export function RaiseIncidentPage() {
  const navigate = useNavigate();
  const { tickets, refreshTickets } = useTickets();

  const [customer, setCustomer] = useState('ForceCloud Labs (4CE Cloud Lab)');
  const [priority, setPriority] = useState('High');
  const [title, setTitle] = useState('Healthcare Product Demo Visit Request: CardioRelief 50mg');
  const [reporterEmail, setReporterEmail] = useState('manager@forcecloudlabs.com');
  const [salesforcePod, setSalesforcePod] = useState('4CE Cloud Lab Org (4cecloudlab7-dev-ed.trailblaze.my.salesforce.com)');
  const [tag, setTag] = useState('sfdc-healthcare-demo-visit');
  const [payload, setPayload] = useState(JSON.stringify({
    summary: "Healthcare Product Demo Visit Request: CardioRelief 50mg",
    description: "Manager requested product demo visit. Doctor: Dr. Sarah Jenkins, Location: Metro General Hospital - Chicago, Drug Product: CardioRelief 50mg, Number of Visits: 4, Date: 2026-09-15",
    doctor: "Dr. Sarah Jenkins",
    location: "Metro General Hospital - Chicago",
    drug_product: "CardioRelief 50mg",
    visits: 4,
    date: "2026-09-15",
    salesforce_org: "4CE Cloud Lab (00DNS00000fT6gj2AC)"
  }, null, 2));

  const [supportTier, setSupportTier] = useState('Autonomous AI Pipeline (1.4s SLA)');

  const [submitting, setSubmitting] = useState(false);

  const [selectedPreset, setSelectedPreset] = useState('healthcare');

  const handlePresetSelect = (presetKey) => {
    setSelectedPreset(presetKey);
    if (presetKey === 'healthcare') handleLoadHealthcarePreset();
    else if (presetKey === 'custom_object') handleLoadCustomObjectPreset();
    else if (presetKey === 'field_relationship') handleLoadFieldRelationshipPreset();
    else if (presetKey === 'missing_field') handleLoadMissingFieldRepairPreset();
  };

  const handleFormatJson = () => {
    try {
      const parsed = JSON.parse(payload);
      setPayload(JSON.stringify(parsed, null, 2));
    } catch (e) {
      // ignore
    }
  };

  const handleLoadHealthcarePreset = () => {
    setTitle('Healthcare Product Demo Visit Request: CardioRelief 50mg');
    setPriority('High');
    setTag('sfdc-healthcare-demo-visit');
    setPayload(JSON.stringify({
      summary: "Healthcare Product Demo Visit Request: CardioRelief 50mg",
      description: "Manager requested product demo visit. Doctor: Dr. Sarah Jenkins, Location: Metro General Hospital - Chicago, Drug Product: CardioRelief 50mg, Number of Visits: 4, Date: 2026-09-15",
      doctor: "Dr. Sarah Jenkins",
      location: "Metro General Hospital - Chicago",
      drug_product: "CardioRelief 50mg",
      visits: 4,
      date: "2026-09-15",
      salesforce_org: "4CE Cloud Lab (00DNS00000fT6gj2AC)"
    }, null, 2));
  };

  const handleLoadCustomObjectPreset = () => {
    setTitle('Create Custom Object in Salesforce: Equipment_Order__c');
    setPriority('Critical');
    setTag('sfdc-custom-object-creation');
    setPayload(JSON.stringify({
      summary: "Create Custom Object in Salesforce: Equipment_Order__c",
      description: "Request to provision new Custom Object Equipment_Order__c (Equipment Order) in Salesforce for tracking hospital hardware requests.",
      object_label: "Equipment Order",
      plural_label: "Equipment Orders",
      api_name: "Equipment_Order__c",
      salesforce_org: "4CE Cloud Lab"
    }, null, 2));
  };

  const handleLoadFieldRelationshipPreset = () => {
    setTitle('Create Custom Field & Lookup Relationship on Case object');
    setPriority('High');
    setTag('sfdc-field-relationship-creation');
    setPayload(JSON.stringify({
      summary: "Create Custom Field & Lookup Relationship on Case object: Doctor_Specialty__c -> Account",
      description: "Add a Lookup field Doctor_Specialty__c to Case referencing Account object in Salesforce.",
      target_object: "Case",
      field_name: "Doctor_Specialty",
      field_type: "Lookup",
      related_to_object: "Account",
      salesforce_org: "4CE Cloud Lab"
    }, null, 2));
  };

  const handleLoadMissingFieldRepairPreset = () => {
    setTitle('Auto-Repair Missing Field Patient_Consent_Date__c & Create Record');
    setPriority('High');
    setTag('sfdc-missing-field-auto-repair');
    setPayload(JSON.stringify({
      summary: "Auto-Repair Missing Field Patient_Consent_Date__c and insert Record into Salesforce",
      description: "Field Patient_Consent_Date__c is missing on Case object. Auto-provision field Patient_Consent_Date__c (Date) and insert Case record.",
      object_name: "Case",
      missing_fields: ["Patient_Consent_Date__c"],
      record_data: {
        Subject: "Patient Consent Form Ingestion",
        Patient_Consent_Date__c: "2026-09-08"
      },
      salesforce_org: "4CE Cloud Lab"
    }, null, 2));
  };

  const handleDispatch = async () => {
    setSubmitting(true);
    try {
      const opPriority = priority === 'Critical' ? 'P1' : priority === 'High' ? 'P1' : priority === 'Medium' ? 'P2' : 'P3';
      const titleLower = (title || "").toLowerCase();
      const payloadLower = (payload || "").toLowerCase();
      const isHighEffort = titleLower.includes("custom object") || 
                           titleLower.includes("field") || 
                           titleLower.includes("relationship") ||
                           payloadLower.includes("provision");
      
      // Dispatch via backend
      fetch(`${BACKEND_API_URL}/jira/issues`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          summary: title || "New Support Incident",
          description: payload || title,
          issue_type: "Task",
          priority: priority === "Critical" || priority === "High" ? "High" : "Medium"
        })
      }).catch(() => {});

      // Add to local state cache for instant UI feedback
      const apiServiceModule = await import('../services/apiService');
      await apiServiceModule.apiService.addCustomTicket({
        title: title,
        description: payload || title,
        operationalPriority: opPriority,
        reporterEmail: reporterEmail,
        customer: customer,
        tag: tag
      });

      if (refreshTickets) await refreshTickets();
      
      if (isHighEffort) {
        navigate('/notifications');
      } else {
        navigate('/tickets');
      }
    } catch (e) {
      console.error("Failed to create Jira issue from UI:", e);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200">
      {/* Page Header & Definition */}
      <div className="flex flex-col space-y-1 bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs">
        <div className="flex items-center gap-3">
          <h1 className="text-2xl lg:text-3xl font-bold text-on-surface tracking-tight">
            Incident Ingestion & AI Automation Testing Portal
          </h1>
        </div>
        <p className="text-sm font-normal text-on-surface-variant">
          Select an automated AI resolution preset template or configure custom ticket parameters to raise and resolve tickets in Jira & Salesforce.
        </p>
      </div>

      {/* AI Preset Template Selector Dropdown */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs">
        <div className="flex items-center gap-2">
          <span className="material-symbols-outlined text-secondary text-lg">auto_awesome</span>
          <span className="text-xs uppercase font-extrabold tracking-wider text-on-surface">AI Automation Preset Template:</span>
        </div>
        <div className="flex-1 max-w-xl">
          <select
            value={selectedPreset}
            onChange={(e) => handlePresetSelect(e.target.value)}
            className="w-full h-10 px-3.5 bg-surface-container-low text-on-surface text-sm font-bold rounded-lg outline-none cursor-pointer border border-outline-variant/30 focus:border-secondary focus:ring-1 focus:ring-secondary shadow-xs"
          >
            <option value="healthcare">1. Healthcare Product Demo Visit (Doctor Visit Record Creation)</option>
            <option value="custom_object">2. Create Custom Salesforce Object (Equipment_Order__c Provisioning)</option>
            <option value="field_relationship">3. Field & Relationship Creation (Doctor_Specialty__c Lookup -&gt; Account)</option>
            <option value="missing_field">4. Auto-Repair Missing Field (Patient_Consent_Date__c &amp; Case Ingestion)</option>
          </select>
        </div>
      </div>

      {/* Main Ingestion Form Workspace */}
      <div className="flex flex-col gap-6 w-full">

        {/* Card: Customer & Enterprise Context */}
        <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
          <div className="flex items-center justify-between pb-2 border-b border-outline-variant/15">
            <div className="flex items-center gap-2">
              <span className="material-symbols-outlined text-secondary text-lg">domain</span>
              <span className="text-base font-bold text-on-surface">Target Enterprise Tenant</span>
            </div>
            <span className="text-xs font-semibold text-on-surface-variant">Org ID: <span className="font-mono text-xs text-on-surface font-bold">00DNS00000fT6gj2AC</span></span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="flex flex-col gap-1.5">
              <label className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Customer Organization</label>
              <select
                value={customer}
                onChange={(e) => setCustomer(e.target.value)}
                className="w-full h-9 px-3 bg-surface-container-low text-on-surface text-xs font-semibold rounded-lg outline-none cursor-pointer border border-outline-variant/20 focus:border-secondary focus:ring-1 focus:ring-secondary shadow-xs"
              >
                <option value="ForceCloud Labs (4CE Cloud Lab)">ForceCloud Labs (4CE Cloud Lab)</option>
                <option value="Metro General Hospital">Metro General Hospital - Chicago</option>
                <option value="Global Health Alliance">Global Health Alliance</option>
              </select>
            </div>

            <div className="flex flex-col gap-1.5">
              <label className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Designated Support Tier</label>
              <select
                value={supportTier}
                onChange={(e) => setSupportTier(e.target.value)}
                className="w-full h-9 px-3 bg-surface-container-low text-on-surface text-xs font-bold rounded-lg outline-none cursor-pointer border border-outline-variant/20 focus:border-secondary focus:ring-1 focus:ring-secondary shadow-xs"
              >
                <option value="Autonomous AI Pipeline (1.4s SLA)">Autonomous AI Pipeline (1.4s SLA)</option>
                <option value="Manual L1 Helpdesk (4h SLA)">Manual L1 Helpdesk (4h SLA)</option>
                <option value="L2 Escalations & Senior Ops (24h SLA)">L2 Escalations & Senior Ops (24h SLA)</option>
                <option value="L3 Engineering & Architecture (48h SLA)">L3 Engineering & Architecture (48h SLA)</option>
              </select>
            </div>

            <div className="flex flex-col gap-1.5">
              <label className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Reporter Email / Agent ID</label>
              <input 
                className="w-full h-9 px-3 bg-surface-container-low text-on-surface text-xs font-medium rounded-lg outline-none border border-outline-variant/20 focus:border-secondary focus:ring-1 focus:ring-secondary shadow-xs" 
                value={reporterEmail} 
                onChange={(e) => setReporterEmail(e.target.value)}
                type="text" 
              />
            </div>

            <div className="flex flex-col gap-1.5">
              <label className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Target Salesforce Pod</label>
              <select 
                value={salesforcePod} 
                onChange={(e) => setSalesforcePod(e.target.value)}
                className="w-full h-9 px-3 bg-surface-container-low text-on-surface text-xs font-semibold rounded-lg outline-none cursor-pointer border border-outline-variant/20 focus:border-secondary focus:ring-1 focus:ring-secondary shadow-xs"
              >
                <option value="4CE Cloud Lab Org (4cecloudlab7-dev-ed.trailblaze.my.salesforce.com)">4CE Cloud Lab Org (Developer Edition)</option>
                <option value="Salesforce Sandbox (CS88)">Salesforce Sandbox (CS88)</option>
              </select>
            </div>
          </div>
        </div>

        {/* Card: Incident Core Details */}
        <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-4">
          <div className="flex items-center justify-between pb-2 border-b border-outline-variant/15">
            <div className="flex items-center gap-2">
              <span className="material-symbols-outlined text-secondary text-lg">bolt</span>
              <span className="text-base font-bold text-on-surface">Incident Specifications & Priority Matrix</span>
            </div>
            <span className="text-xs text-secondary font-bold">AI Agent Workflow: Enabled</span>
          </div>

          <div className="flex flex-col gap-1.5">
            <label className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Incident Title</label>
            <input
              className="w-full h-10 px-3.5 bg-surface-container-low text-on-surface text-sm font-bold rounded-lg outline-none border border-outline-variant/20 focus:border-secondary focus:ring-1 focus:ring-secondary shadow-xs"
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </div>

          <div className="flex flex-col gap-1.5">
            <label className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Operational Priority Level</label>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              <button
                onClick={() => setPriority('Critical')}
                className={`p-3 rounded-lg text-left transition-all border ${
                  priority === 'Critical' ? 'bg-error-container text-on-error-container border-error/40 shadow-xs' : 'bg-surface-container-low hover:bg-surface-container border-outline-variant/15'
                }`}
                type="button"
              >
                <div className="flex items-center justify-between mb-1">
                  <span className="text-xs font-bold text-error flex items-center gap-1">
                    <span className="h-2 w-2 rounded-full bg-error"></span>
                    Critical
                  </span>
                  <span className="text-xs text-on-surface-variant font-medium">&lt; 15 min</span>
                </div>
                <p className="text-xs text-on-surface-variant leading-tight">Total core flow outage, zero workaround</p>
              </button>

              <button
                onClick={() => setPriority('High')}
                className={`p-3 rounded-lg text-left transition-all border ${
                  priority === 'High' ? 'bg-secondary-fixed text-on-secondary-fixed border-secondary/40 shadow-xs font-semibold' : 'bg-surface-container-low hover:bg-surface-container border-outline-variant/15'
                }`}
                type="button"
              >
                <div className="flex items-center justify-between mb-1">
                  <span className="text-xs font-bold text-secondary flex items-center gap-1">
                    <span className="h-2 w-2 rounded-full bg-secondary"></span>
                    High
                  </span>
                  <span className="text-xs text-on-surface-variant font-medium">&lt; 1 hr</span>
                </div>
                <p className="text-xs text-on-surface-variant leading-tight">Healthcare Demo / Key process priority</p>
              </button>

              <button
                onClick={() => setPriority('Medium')}
                className={`p-3 rounded-lg text-left transition-all border ${
                  priority === 'Medium' ? 'bg-surface-container-high text-on-surface border-outline-variant/30 shadow-xs font-semibold' : 'bg-surface-container-low hover:bg-surface-container border-outline-variant/15'
                }`}
                type="button"
              >
                <div className="flex items-center justify-between mb-1">
                  <span className="text-xs font-bold text-on-surface flex items-center gap-1">
                    <span className="h-2 w-2 rounded-full bg-secondary"></span>
                    Medium
                  </span>
                  <span className="text-xs text-on-surface-variant font-medium">&lt; 4 hrs</span>
                </div>
                <p className="text-xs text-on-surface-variant leading-tight">Standard operational ticket</p>
              </button>

              <button
                onClick={() => setPriority('Low')}
                className={`p-3 rounded-lg text-left transition-all border ${
                  priority === 'Low' ? 'bg-surface-container-high text-on-surface border-outline-variant/30 shadow-xs font-semibold' : 'bg-surface-container-low hover:bg-surface-container border-outline-variant/15'
                }`}
                type="button"
              >
                <div className="flex items-center justify-between mb-1">
                  <span className="text-xs font-bold text-on-surface flex items-center gap-1">
                    <span className="h-2 w-2 rounded-full bg-outline"></span>
                    Low
                  </span>
                  <span className="text-xs text-on-surface-variant font-medium">Standard Tier</span>
                </div>
                <p className="text-xs text-on-surface-variant leading-tight">Minor update or low priority</p>
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="flex flex-col gap-1.5">
              <label className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Ingestion Queue Tag</label>
              <input 
                className="w-full h-9 px-3 bg-surface-container-low text-on-surface font-mono text-xs font-semibold rounded-lg outline-none border border-outline-variant/20 focus:border-secondary focus:ring-1 focus:ring-secondary shadow-xs" 
                value={tag} 
                onChange={(e) => setTag(e.target.value)}
                type="text" 
              />
            </div>
          </div>

          {/* Raw Error Log Textarea */}

          <div className="flex flex-col gap-1.5">
            <div className="flex items-center justify-between">
              <label className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Incident Payload / Task Description</label>
              <div className="flex items-center gap-2 text-xs">
                <button onClick={handleFormatJson} className="text-secondary font-bold hover:underline" type="button">Format JSON</button>
                <span className="text-outline-variant">|</span>
                <button onClick={() => setPayload('')} className="text-on-surface-variant font-semibold hover:text-on-surface" type="button">Clear</button>
              </div>
            </div>

            <div className="rounded-lg bg-surface-container p-3 shadow-xs flex flex-col gap-2 border border-outline-variant/20">
              <div className="flex items-center justify-between pb-1">
                <div className="flex items-center gap-2 text-xs text-on-surface-variant">
                  <span className="flex items-center gap-1 font-bold text-secondary">
                    <span className="material-symbols-outlined text-sm">terminal</span>
                    jira_incident_payload.json
                  </span>
                  <span>•</span>
                  <span>UTF-8</span>
                  <span>•</span>
                  <span>{payload.length} chars</span>
                </div>
              </div>
              <textarea
                className="w-full bg-surface-container-lowest text-on-surface font-mono text-xs p-3 rounded-lg outline-none resize-y leading-relaxed shadow-xs focus:ring-1 focus:ring-secondary border border-outline-variant/20"
                rows={7}
                value={payload}
                onChange={(e) => setPayload(e.target.value)}
                spellCheck="false"
              />
            </div>
          </div>
        </div>

        {/* Bottom Action Trigger Cluster */}
        <div className="flex flex-col sm:flex-row items-center justify-between gap-4 pt-1">
          <div className="flex items-center gap-2 text-xs text-on-surface-variant font-semibold">
            <span className="material-symbols-outlined text-sm text-secondary">verified</span>
            <span>Connected to Jira & Salesforce</span>
          </div>
          <div className="flex items-center gap-3 w-full sm:w-auto justify-end">
            <button 
              onClick={handleDispatch} 
              disabled={submitting}
              className="h-10 px-5 rounded-lg bg-primary text-on-primary hover:bg-primary/90 text-xs font-bold flex items-center gap-2 transition-all shadow-xs active:scale-95 disabled:opacity-50" 
              type="button"
            >
              {submitting ? (
                <>
                  <span className="material-symbols-outlined text-base animate-spin">autorenew</span>
                  <span>Creating Ticket in Jira...</span>
                </>
              ) : (
                <>
                  <span className="material-symbols-outlined text-base">add_circle</span>
                  <span>Raise New Ticket in Jira</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

