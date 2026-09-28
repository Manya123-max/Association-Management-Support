# 🚀 Implementation Plan: Multi-Tier Salesforce AI Agentic System

This document outlines the step-by-step **Implementation Plan** for building the enterprise Multi-Tier Salesforce Agentic Support System based on the [`SYSTEM_ARCHITECTURE.md`](file:///c:/Users/manya/Downloads/Customer%20Management%20Support/SYSTEM_ARCHITECTURE.md) blueprint.

---

## 📅 Roadmap Overview

```mermaid
gantt
    title System Implementation Roadmap
    dateFormat  YYYY-MM-DD
    section Phase 1: Foundation
    Multi-Project Setup & Config Loader     :p1, 2026-10-01, 5d
    section Phase 2: Classification
    3-Basis Classifier & Coordinator Agent :p2, after p1, 7d
    section Phase 3: Knowledge & Ingestion
    Golden KB RAG & Jira Step Extractor     :p3, after p2, 8d
    section Phase 4: Specialist Agents
    Salesforce Domain Specialist Agents      :p4, after p3, 10d
    section Phase 5: Warning & Pop-Up Modal
    Human Permission Modal & State Engine   :p5, after p4, 6d
    section Phase 6: Memory & Self-Learning
    Episodic Memory & Pattern Distiller     :p6, after p5, 7d
    section Phase 7: Testing & Delivery
    E2E Verification & Production Readiness :p7, after p6, 5d
```

---

## 🎯 Phase Breakdown & Execution Steps

### 🔹 Phase 1: Multi-Project Foundation & Directory Partitioning
**Goal**: Establish isolated project context namespaces and dynamic environment loading for multi-tenant Salesforce orgs.

#### Key Deliverables:
1. Create `backend/projects/` folder structure:
   ```
   backend/projects/
   ├── Project_Alpha/
   │   ├── project_config.json
   │   ├── schema_metadata/
   │   ├── sops/
   │   ├── kb/
   │   └── memory/
   ├── Project_Beta/
   └── Project_Gamma/
   ```
2. Implement `ProjectContextService` (`backend/app/services/project_context_service.py`):
   - Dynamic project context loader by Jira `project_key` or payload metadata.
   - Credentials isolation & Simple-Salesforce client instance caching per project context.

---

### 🔹 Phase 2: Coordinator Agent & 3-Basis Tier Classifier (L1, L2, L3)
**Goal**: Build the intelligent routing engine evaluating tickets against Security Risk, Agent Technical Effort, and Human Effort Optimization.

#### Key Deliverables:
1. Implement `ThreeBasisClassifier` (`backend/app/services/agents/ticket_classifier.py`):
   - **Security Risk Evaluator**: Checks privilege escalation flags (`Modify All Data`, `Manage Users`, DDL mutations).
   - **Agent Effort Evaluator**: Calculates step count, dry-run requirements, and dependency depth.
   - **Human Optimization Evaluator**: Assigns execution mode (`AUTONOMOUS_L1`, `WARNING_POPUP_L2`, `HUMAN_ESCALATE_L3`).
2. Build `CoordinatorAgent` (`backend/app/services/agents/coordinator_agent.py`):
   - Driven by Claude SDK with explicit JSON schema output.
   - Parses ticket, determines category, queries project SOPs, and dispatches to Specialist Agents.

---

### 🔹 Phase 3: Golden Knowledge Base & Jira Step Extractor Pipeline
**Goal**: Integrate RAG for evolving Salesforce policies/documentation and unstructured Jira instruction parsing.

#### Key Deliverables:
1. Build `GoldenKBService` (`backend/app/services/kb/golden_kb_service.py`):
   - Hybrid Vector Search (Qdrant / pgvector) + BM25 keyword matching for Salesforce docs, release notes, and org SOPs.
   - Policy Guardrail Engine validating proposed mutations against latest policy rules.
2. Build `JiraStepExtractor` (`backend/app/services/jira_step_extractor.py`):
   - Regex + NER extractor for 15/18-character Salesforce Object IDs (`001`, `003`, `005`, `500`, `a0X`).
   - Natural language step parser converting explicit user instructions into structured execution DAGs.

---

### 🔹 Phase 4: Domain Specialist Agents & Salesforce API Integration
**Goal**: Implement domain-specific Claude SDK agents for executing Salesforce mutations safely.

#### Key Deliverables:
1. **IdentityAccessAgent**: Password resets, user creation/unlock, profile & permission set assignment, license management.
2. **DataOpsAgent**: Record creation/updates, relationship linking, case creation and routing.
3. **SchemaAdminAgent**: Custom field/object DDL, picklists, validation rules, page layout updates.
4. **AppFeatureAgent**: Application feature error diagnosis, Apex/Flow log inspection, feature flag toggles.
5. **Salesforce Service Enhancements** (`backend/app/services/salesforce_service.py`):
   - Simple-Salesforce wrappers for Metadata API, REST API, and Tooling API.

---

### 🔹 Phase 5: Interactive Warning & Human Permission Pop-Up System
**Goal**: Build the human-in-the-loop approval window in React and FastAPI state lock engine.

#### Key Deliverables:
1. **Backend Approval Engine** (`backend/app/api/v1/approvals.py` & `agent_run_store.py`):
   - Save pending execution plans with security warning details.
   - Expose `/api/v1/approvals/{plan_id}/grant` and `/api/v1/approvals/{plan_id}/reject` endpoints.
2. **Frontend Permission Pop-Up Modal** (`frontend/src/components/ApprovalWarningModal.jsx`):
   - Renders Security Risk Warning callout, impacted user/object count, and proposed agent steps.
   - Provides 1-click **"Grant Permission & Execute"** action.
3. **Real-Time Webhook / SSE Integration**:
   - Pushes live pop-up triggers to React UI and Jira comment buttons.

---

### 🔹 Phase 6: Self-Learning Memory System & Audit Reporting
**Goal**: Enable continuous learning from successful ticket trajectories and human approval feedback.

#### Key Deliverables:
1. **Episodic Memory Bank** (`backend/app/services/memory/episodic_memory_service.py`):
   - Records trajectory embeddings `(Symptom, Hints, Tools Executed, Outcome, Human Rating)`.
2. **Pattern Distiller**:
   - Converts 3+ successful resolutions into standard SOP templates.
   - Auto-escalates high-confidence L2 routines to L1 autonomous resolution.
3. **Reporting & Audit Agent** (`backend/app/services/agents/reporting_agent.py`):
   - Generates formatted execution summaries for Salesforce Chatter / Notes and Jira ticket resolution comments.

---

### 🔹 Phase 7: End-to-End Testing, Verification & Deployment
**Goal**: Validate full system execution across L1, L2, and L3 ticket suites.

#### Key Deliverables:
1. **Test Suite**:
   - Synthetic Jira webhook triggers for all ticket categories (Password Reset, PermSet Grant, Field Addition, Apex Error).
   - Mock Salesforce Sandbox integration testing.
2. **Deployment Package**:
   - Multi-container `docker-compose.yml` (FastAPI Backend, React Frontend, Qdrant Vector DB, Redis Worker Queue).

---

## 🛠️ Verification & Milestone Checklist

- [ ] Multi-Project directory partitioning verified (`backend/projects/Project_Alpha`).
- [ ] 3-Basis Classification Engine returning precise L1, L2, L3 tiers.
- [ ] Golden KB hybrid search returning relevant Salesforce documentation & policy guardrails.
- [ ] Jira Step Extractor identifying Salesforce IDs (`001`, `005`, `500`) and structured steps.
- [ ] Domain Specialist Agents executing Salesforce API calls cleanly.
- [ ] Interactive Warning Pop-Up Modal triggering on L2 tickets and executing upon permission grant.
- [ ] Episodic Memory saving resolution trajectories and updating Golden KB.
