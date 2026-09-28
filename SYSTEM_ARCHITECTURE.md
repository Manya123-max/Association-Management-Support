# 🏛️ Multi-Tier Salesforce Agentic Support System — Architecture & Tool Blueprint

## 1. Executive Summary & Core System Objectives

This document presents the complete **System Architecture & Tool Selection Blueprint** for an enterprise AI Support Engine built on the **Claude SDK**. The system automates and assists in resolving Salesforce support tickets across three complexity tiers (**L1, L2, L3**) based on **Salesforce Security Policies**, **Agent Effort & Complexity**, and **Human Effort Optimization**.

When elevated security risk or complex agent effort is detected (Tier 2), the system generates a **Warning & Human Permission Pop-Up Modal** in the UI/Jira. Once permission is granted by a human, the agent autonomously executes the resolution in Salesforce, verifies the result, and generates an audit report.

```
                           +-------------------------------------+
                           |   Jira Ticket Ingestion Webhook     |
                           +------------------+------------------+
                                              |
                                              v
                           +-------------------------------------+
                           |      Coordinator Agent (Claude)      |
                           |   - 3-Basis Scoring (L1/L2/L3)      |
                           |   - Category & Project Context      |
                           |   - Policy & Security Check         |
                           +------------------+------------------+
                                              |
               +------------------------------+------------------------------+
               |                              |                              |
               v                              v                              v
    +--------------------+         +--------------------+         +--------------------+
    |   Tier 1 (L1)      |         |   Tier 2 (L2)      |         |   Tier 3 (L3)      |
    | Autonomous Claude  |         | Warning & Approval |         | Human Escalate     |
    | Specialist Agent   |         | Pop-Up Window Gate |         | AI Co-Pilot Assist |
    +---------+----------+         +---------+----------+         +---------+----------+
              |                              |                              |
              |                   [Human Grants Permission]                 |
              |                              |                              |
              +------------------------------+------------------------------+
                                              |
                                              v
                           +-------------------------------------+
                           |       Salesforce Execution Engine   |
                           | (REST / Tooling API / User & Meta)  |
                           +------------------+------------------+
                                              |
                                              v
                           +-------------------------------------+
                           |  Self-Learning & Audit Report Agent |
                           | - Update Golden KB & Episodic Memory|
                           | - Generate Salesforce & Jira Summary|
                           +-------------------------------------+
```

---

## 2. 🧰 Comprehensive Tool Selection Matrix

The following production-ready open-source and enterprise tools have been selected for each component of the architecture:

| Component | Selected Tool / Framework | Purpose & Rationale |
| :--- | :--- | :--- |
| **Agent Reasoning Engine** | **Claude SDK (`@anthropic-ai/sdk` / `anthropic` Python)** | Unmatched reasoning accuracy, explicit tool-use calling, strict JSON output formatting, and prompt-caching capabilities for lower latency. |
| **Backend API Framework** | **Python FastAPI + Pydantic v2 + Uvicorn** | High-performance asynchronous endpoint handling for incoming Jira webhooks, webhook signature verification, and streaming response support. |
| **Frontend UI & Approval Modal** | **React 18 + Vite + Tailwind CSS + Headless UI** | Modern, responsive UI rendering ticket queues, live execution streams, and interactive **Warning & Permission Pop-Up Modals**. |
| **Salesforce Integration API** | **`simple-salesforce` + Salesforce Tooling API** | Standardized Python wrappers for Salesforce REST API (SObjects), Metadata API (Field/Object DDL), and Tooling API (Apex/Flow debugging). |
| **Jira Integration & Webhooks** | **Atlassian Jira Cloud REST API v3 + Atlassian Rovo MCP** | Listens to Jira `jira:issue_created` webhooks, parses ticket attachments/comments, posts AI execution plans, and syncs status updates. |
| **Golden KB & Memory Vector DB** | **Qdrant (or pgvector / ChromaDB)** | Hybrid vector search (dense embeddings + BM25 sparse keyword search) with metadata filtering for project context isolation. |
| **Asynchronous Task Queue** | **Redis + Celery / ARQ (Async Redis Queue)** | Manages background execution of multi-step agent plans, retry loops, rate limits, and approval state locks. |
| **Policy Engine & Guardrails** | **OPA (Open Policy Agent) / Custom Pydantic Guardrails** | Evaluates proposed Salesforce mutations against org security rules, license caps, and permission boundary limits. |

---

## 3. 🎯 3-Basis Ticket Classification Matrix (L1, L2, L3)

Tickets are evaluated against **3 Core Criteria** to calculate a overall classification score:

1. **Salesforce Security Policies & Compliance Risk**: Evaluates privilege elevation, DDL schema impact, and data sensitivity.
2. **Agent Technical Effort & Step Complexity**: Evaluates the number of required tool calls, multi-object dependency chains, and sandbox validation requirements.
3. **Human Effort Optimization (Less Manual Work)**: Balances complete automation against human sign-off control for sensitive operations.

| Ticket Tier | Security Risk Score (1-10) | Agent Effort Score (1-10) | Execution Mode & Human Workflow | Example Ticket Categories |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1 (L1)** | **Low (1 - 3)**<br>*Standard user access, routine record ops, baseline policies* | **Low (1 - 3)**<br>*1 to 2 API steps (direct mutation)* | **100% Autonomous (Zero Manual Touch)**<br>Specialist agent executes directly, verifies, and posts resolution report to Jira & SFDC. | - Password reset / unlock account<br>- Routine user creation (Standard Profile)<br>- Standard Case creation / assignment<br>- Standard object record update<br>- Standard license assignment within existing org caps |
| **Tier 2 (L2)** | **Medium (4 - 7)**<br>*Permission Set modification, Custom Fields, Picklists, Bulk ops* | **Medium (4 - 7)**<br>*3 to 6 steps (Dry-run + Metadata DDL + Layout assignment)* | **Semi-Autonomous (Warning & Pop-Up Permission Gate)**<br>Agent generates plan -> Triggers Warning Pop-Up -> Human approves -> Agent resolves autonomously in Salesforce. | - Add/Modify Custom Fields & Picklists<br>- Assign Permission Sets / Roles with elevated access<br>- Bulk record updates / CSV import<br>- Application Feature Flag toggles<br>- Custom Validation Rule updates |
| **Tier 3 (L3)** | **High (8 - 10)**<br>*`Modify All Data`, Apex code, Org architectural changes* | **High (8 - 10)**<br>*7+ steps or complex diagnostic debugging* | **Human Escalation + AI Co-Pilot**<br>Coordinator assigns ticket to Human Engineer; AI Agent provides diagnostic package, stack trace, and draft solution. | - Custom Apex/Visualforce/LWC bugs<br>- Cross-org data migrations<br>- Security compliance policy exception requests<br>- Broken API integration endpoints |

---

## 4. ⚠️ Warning & Human Permission Pop-Up System Architecture

To ensure security while minimizing manual effort, Tier 2 tickets trigger an interactive **Warning & Permission Pop-Up Window** in the Resolution Workspace.

```
       Incoming Ticket (Tier 2 Detected)
                      │
                      ▼
         [Coordinator & Specialist Agent]
      1. Generates Dry-Run Execution Plan
      2. Identifies Specific Security & Effort Warnings
                      │
                      ▼
       +-------------------------------------------------------------+
       |   ⚠️ HUMAN PERMISSION REQUIRED (APPROVAL POP-UP MODAL)       |
       +-------------------------------------------------------------+
       | Ticket: JIRA-1042 - Assign Permission Set "Sales Manager"    |
       |                                                             |
       | ⚠️ SECURITY WARNING:                                         |
       | - Grants 'Delete' access on Opportunity Object.              |
       | - Impacts 14 active user accounts in Org 'Sales_Prod'.       |
       |                                                             |
       | 🤖 PROPOSED AGENT STEPS (Automated Execution):              |
       | 1. Query User IDs for 14 target users.                       |
       | 2. Assign PermissionSetAssignment ID `0PS8b000000X...`.     |
       | 3. Verify assignment via SFDC REST API.                      |
       | 4. Log audit report in Case Chatter & Jira.                 |
       |                                                             |
       | [ ❌ Reject / Request Edit ]   [ ✅ Grant Permission & Execute ]|
       +-------------------------------------------------------------+
                      │
                      ├──────────────────────────┐
                      ▼                          ▼
         [✅ Permission Granted]      [❌ Permission Denied]
                      │                          │
                      ▼                          ▼
     Agent Executes Autonomously      Execution Halted /
     in Salesforce, Verifies,         Ticket Escalate to
     and Posts Resolution Summary     Human Queue
```

### 4.1 Pop-Up Interaction Flow Mechanics
1. **Warning Generation**: The agent evaluates the proposed Salesforce API calls against security policies (e.g. number of impacted users, elevated permission flags, DDL mutations).
2. **Modal Trigger**: A WebSocket or SSE (Server-Sent Events) notification opens the **Permission Modal Window** in the React frontend and sends an interactive Jira Action button.
3. **One-Click Human Approval**: The human reviewer reviews the warning summary and clicks **"Grant Permission & Execute"**.
4. **Autonomous Resolution Execution**: The moment permission is granted, the Specialist Agent takes over, executes all steps in Salesforce, confirms success, and publishes the resolution summary.

---

## 5. Coordinator & Specialist Agent Topology (Claude SDK)

```mermaid
flowchart TD
    SubGraph1[Coordinator Agent] -->|Inspects Ticket & Project Context| Scoring[3-Basis Classification Engine]
    Scoring -->|Queries Golden KB & Project SOPs| PolicyEngine[Policy & Guardrail Engine]
    
    PolicyEngine -->|L1 Ticket| AgentL1[Specialist Agent Pool]
    PolicyEngine -->|L2 Ticket| PopUpGate[Warning & Permission Pop-Up Gate]
    PolicyEngine -->|L3 Ticket| AgentL3[Human Engineer + AI Co-Pilot]

    PopUpGate -->|Human Grants Permission| AgentL2[Specialist Agent Pool]

    subgraph AgentPool[Specialist Agent Pool]
        A1[Identity & Access Specialist<br/>User/Password/Profiles/Licenses]
        A2[Data & Case Operations Specialist<br/>Record Creation/Updates/Case Mgmt]
        A3[Schema & Admin Specialist<br/>Custom Fields/Objects/Validation Rules]
        A4[App Feature & Diagnostic Specialist<br/>Feature Flags/Integration/App Issues]
    end

    AgentL1 --> AgentPool
    AgentL2 --> AgentPool
    
    AgentPool -->|Executes API Calls| SFDC[Salesforce Org Engine]
    SFDC -->|Generates Execution Logs| Reporter[Reporting & Audit Agent]
    Reporter -->|Posts Resolution Summary| JiraSFDC[Salesforce & Jira Sync]
    Reporter -->|Writes Success Trajectory| Learning[Self-Learning Memory Bank]
```

---

## 6. Golden Knowledge Base & Self-Learning Memory Engine

### 6.1 Dynamic Golden KB
- **Salesforce Policy Sync**: Scraping official documentation, release notes (Spring/Summer/Winter), and enterprise security SOPs.
- **Hybrid RAG Retrieval**: Qdrant vector search with metadata filters for project isolation.

### 6.2 Self-Learning Memory Bank
- **Episodic Case Store**: Saves problem symptoms, Jira hints, executed tool calls, and human approval notes.
- **Pattern Distillation**: When 3+ similar tickets are successfully resolved, the system distills them into reusable SOP templates.
- **Automated Promotion**: Routine Tier 2 tickets with 100% positive human approval history can be auto-promoted to Tier 1 autonomous resolution.

---

## 7. Multi-Project Context Isolation Structure

```
projects/
├── Project_Alpha/            <-- Project A (e.g. Sales Cloud Org 1)
│   ├── project_config.json   <-- Org Credentials, Sandboxes, API Versions
│   ├── schema_metadata/      <-- Custom Objects & Fields
│   ├── sops/                 <-- Project-specific Rules
│   ├── kb/                   <-- Project Documentation
│   └── memory/               <-- Project-Isolated Memory Store
├── Project_Beta/             <-- Project B (e.g. Service Cloud Org 2)
└── Project_Gamma/            <-- Project C (e.g. Veeva Quality Org)
```

---

## 8. Technology Stack Summary

| Layer | Tool | Purpose |
| :--- | :--- | :--- |
| **Agent AI** | **Claude SDK (`anthropic`)** | Reasoning, Tool Calling, Plan Generation |
| **Backend API** | **FastAPI (Python 3.11+)** | Webhook Server & Async Execution |
| **Frontend UI** | **React + Tailwind CSS** | Workspace & Permission Warning Modal |
| **Salesforce** | **Simple-Salesforce & Tooling API** | Salesforce REST / Metadata API Calls |
| **Jira** | **Jira REST API v3 / Rovo MCP** | Ingestion & Ticket Status Sync |
| **Vector DB** | **Qdrant / pgvector** | Golden KB RAG & Episodic Memory |
| **Task Queue** | **Redis + Celery / ARQ** | Background Agent Worker Threads |
