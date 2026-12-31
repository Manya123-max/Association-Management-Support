# Executive Architectural Approach Plan: Salesforce Profile & Role Hierarchy-Based Multi-View Application & Targeted Approval Routing

---

## 1. Current State vs. Target State Analysis

### Current System Architecture
- **Flat Authentication & Roles**: `backend/app/core/auth.py` defines 4 generic roles (`admin`, `approver`, `operator`, `viewer`) authenticated via static API keys.
- **Broadcast Notifications**: `notification_service.py` broadcasts approval requests globally to all users. Every user sees the same notification badge and list.
- **Unpartitioned Approval Gate**: `POST /api/v1/tickets/{issue_key}/approve` checks only `require_role(["approver", "admin"])`. Any approver can approve any ticket, regardless of whether it involves IAM user deactivation, database schema DDL, or sales cycle plan bulk loads.
- **Hardcoded Single User in UI**: The frontend layout (`Sidebar.jsx`) displays a static user (`Alex Chen — L1 Support Engineer`) with identical navigation and permissions across all sessions.

### Target System Architecture
- **Salesforce-Native Profile & Role Alignment**: Synchronize or map directly to Salesforce `Profile`, `UserRole`, and `PermissionSet` models.
- **Targeted Approval Notification Dispatch**: When the AI agent stages an approval-gated plan (L2/L3), it analyzes the ticket category, target SObjects, and risk tier to tag the notification specifically to the **authorized profile/role**.
- **Role-Tailored Application Views**: Different Salesforce personas log in and see filtered queues, domain-specific dashboards, and actionable buttons tailored strictly to their responsibilities. Unauthorized profiles see read-only summaries with an audit banner explaining who holds approval authority.

---

## 2. Salesforce Profile & Role Hierarchy Architecture Model

Salesforce separates permissions into two orthogonal concepts:
1. **Profiles (`Profile` SObject)**: Define **what** a user can do (CRUD permissions on SObjects, Tooling API access, `Manage Users`, `Customize Application`).
2. **Roles (`UserRole` SObject)**: Define **what records and whose requests** a user can access and approve via managerial reporting hierarchy (`User.ManagerId`, `UserRole.ParentRoleId`).

```mermaid
flowchart TD
    subgraph SF_Org["Salesforce Org Hierarchy"]
        CEO["VP / Executive Leadership<br/>(System Administrator / ARB)"]
        IT_Sec["Head of Security & Compliance<br/>(Security Admin Profile)"]
        SF_Arch["Salesforce Technical Architect<br/>(Enterprise Release Profile)"]
        Sales_Ops["Director of Sales Operations<br/>(Business Operations Profile)"]
        Support_Lead["IT Support / Helpdesk Lead<br/>(Service Desk Lead Profile)"]
        Agent_L1["Tier 1 / Support Engineer<br/>(Standard Support Profile)"]

        CEO --> IT_Sec
        CEO --> SF_Arch
        CEO --> Sales_Ops
        Sales_Ops --> Support_Lead
        Support_Lead --> Agent_L1
    end

    subgraph Ticket_Router["ResolveNow Agent Dynamic Approval Routing"]
        T1["IAM / Leaver Deactivation<br/>(Tier 2/3)"] -->|Requires| IT_Sec
        T2["Custom Object / Field DDL<br/>(Tier 2)"] -->|Requires| SF_Arch
        T3["Cycle Plan Bulk Ingestion<br/>(Tier 2)"] -->|Requires| Sales_Ops
        T4["Password Reset / Standard Ops<br/>(Tier 1 Autonomous)"] -->|Auto-Resolved| Agent_L1
    end
```

---

## 3. The 6 Enterprise Personas & Profile-Tailored Views

| Persona / Salesforce Profile | Salesforce Permissions & Equivalents | Tailored UI View & Capabilities | Approval Authority Scope |
| :--- | :--- | :--- | :--- |
| **1. Salesforce System Administrator** | `ModifyAllData`, `ManageUsers`, `CustomizeApplication` | **Full Platform Console**: Access to all projects, agent configurations, raw execution sandbox, and global emergency override controls. | **Global / Superuser**: Can approve any ticket; receives notifications for system-wide failures and unhandled escalations. |
| **2. Salesforce Technical Architect / Release Manager** | `CustomizeApplication`, `ModifyMetadataViaApex` | **Schema & Architecture Console**: Focused on DDL mutations, custom fields, objects, relationships, and GitHub code execution tasks. | **Schema & Code Changes**: Approval of custom objects, field provisioning, Apex/LWC code deployments, and flow modifications. |
| **3. Security & IAM Operations Lead** | `ManageUsers`, `AssignPermissionSets`, `ManageInternalUsers` | **Identity & Access Console**: Displays user lifecycle requests, permission set grants, restricted entitlement warnings, and leaver deactivations. | **Security & Access**: User provisioning, deactivation, privileged permission sets (e.g., *View All Data*), and license shifting. |
| **4. Sales / Business Operations Lead** | `EditAll on Cycle_Plan__c`, `ViewAllForecasts` | **Business Data Operations Console**: Displays bulk data ingestion DAGs, spreadsheet validation previews, territory reassignments, and account merges. | **Commercial Data Operations**: Approval of multi-sheet cycle plan loads, mass updates, and duplicate record merges. |
| **5. Tier 1 / Tier 2 Support Specialist** | Standard CRM Object access (`Read/Write Cases, Accounts`) | **Operational Dispatch Queue**: High-density ticket queue, autonomous execution simulation, and diagnostic telemetry. | **L1 Operational Triage**: Can execute autonomous playbooks and investigate; approval buttons on L2/L3 tickets appear in **view-only locked state**. |
| **6. Compliance & Security Auditor** | `ViewAllData`, `ViewSetupConfig` (No Edit rights) | **Audit & Governance Workspace**: Immutable PostgreSQL audit logs, cryptographic plan hash records, SOQL readback verification proofs, and Jira sync trails. | **Read-Only / No Approval**: Cannot approve or execute changes; dedicated audit export capabilities. |

---

## 4. Technical Architecture: How to Implement Targeted Notification & Approval Routing

### A. Database Schema Extensions (Multi-Profile & Role Model)
Extend `backend/app/models/db_models.py` with Salesforce-aligned profile and user entities:

```python
# Proposed Schema Extension
class UserProfile(Base):
    __tablename__ = "user_profiles"
    id = Column(String(64), primary_key=True)                  # e.g., "prof_salesforce_admin", "prof_security_lead"
    name = Column(String(128), nullable=False)                # "Salesforce Security Administrator"
    salesforce_profile_name = Column(String(128), index=True) # Matches SFDC Profile.Name
    category_authorities = Column(JSON, default=list)         # ["IAM", "Security", "AccessControl"]
    can_approve_tiers = Column(JSON, default=list)            # ["L1", "L2", "L3"]
    allowed_navigation_routes = Column(JSON, default=list)    # ["/tickets", "/notifications", "/history"]

class UserAccount(Base):
    __tablename__ = "user_accounts"
    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), ForeignKey("tenants.id"))
    username = Column(String(128), unique=True, index=True)
    email = Column(String(255), unique=True, index=True)
    profile_id = Column(String(64), ForeignKey("user_profiles.id"))
    salesforce_user_id = Column(String(32), nullable=True)    # e.g. "005..."
    salesforce_role_id = Column(String(32), nullable=True)    # e.g. "00E..."
    manager_id = Column(String(64), nullable=True)            # Manager reporting hierarchy
```

### B. Dynamic Routing in Agent Orchestration
When `coordinator_agent.py` stages an approval-gated plan (`approval_store.stage_pending_plan`):
1. **Playbook Approver Lookup**: Retrieve `approver_roles` from the verified playbook (e.g., `PB-USER-02-DEACTIVATE` designates `["security_lead", "salesforce_admin"]`).
2. **Salesforce Context Enrichment**: If the ticket targets a specific user (e.g., deactivating User `A`), query Salesforce for `User.ManagerId` and `UserRole.ParentRoleId` to resolve the direct supervisor.
3. **Targeted Notification Payload**:
   ```json
   {
     "notif_id": "notif-approval-required-KAN-104-1732440000",
     "ticket_id": "KAN-104",
     "type": "approval-required",
     "target_profiles": ["security_lead", "salesforce_admin"],
     "target_salesforce_role": "VP_Information_Security",
     "title": "Approval Required: User Deactivation for Suriya Kris",
     "governance_tier": "L3 Escalated",
     "plan_hash": "a1b2c3d4..."
   }
   ```
4. **SSE Event Stream Filtering**:
   - `events.py` filters real-time server-sent events: a user logged in as `sales_operations_lead` only receives approval pings relevant to business data, while `security_lead` receives IAM alerts.

### C. Backend Authorization Gate in `/tickets/{issue_key}/approve`
Update `tickets.py` to enforce that the approving user's profile matches the ticket's target authorization:
```python
# Validation Check at Approval Time
required_profiles = staged_plan.get("target_profiles", ["salesforce_admin"])
current_user_profile = current_user.get("profile_id") # e.g., "security_lead"

if current_user_profile != "salesforce_admin" and current_user_profile not in required_profiles:
    raise HTTPException(
        status_code=403,
        detail=f"Approval Authority Mismatch: This action requires authorization from one of {required_profiles}. Current profile: {current_user_profile}."
    )
```

---

## 5. Frontend Multi-Profile View Design

### A. Dual-Mode Authentication / Profile Switching
1. **Development & Demo Mode (Interactive Persona Switcher)**:
   - Place a profile switch selector in the top-right header (or bottom of sidebar).
   - Allows stakeholders and clients during demos to switch between *Alex Chen (L1 Support)*, *Sarah Connor (Security Lead)*, *David Kim (Architect)*, and *Elena Vance (Sales Ops)* with one click to see the UI adapt in real time.
2. **Production Mode (Salesforce Connected App OAuth SSO)**:
   - Users log in via Salesforce OAuth 2.0 Web Server Flow (`/login/salesforce`).
   - The backend reads the user’s live `Profile.Name` and `UserRole.Name` from Salesforce and assigns the corresponding UI view and permission set.

### B. Dynamic View Tailoring per Profile Wireframe

```
┌──────────────────────────────────────────────────────────────────────────────────┐
│                             ResolveNow Header                                    │
│  [Search Tickets...]    [Persona Switcher: Security Lead ▼]   (🔔 2 IAM Alerts)  │
└──────────────────────────────────────────────────────────────────────────────────┘
┌─────────────────────┬────────────────────────────────────────────────────────────┐
│ Navigation Sidebar  │ Resolution Workspace (Ticket KAN-104: Deactivate User)      │
│                     │                                                            │
│ • Dashboard         │ [Tier 3 Escalated] [IdentityAccessAgent Active]            │
│ • Tickets Queue     │                                                            │
│ • Notifications (2) │ Proposed Plan: Deactivate Salesforce User & Freeze Login   │
│ • IAM Governance    │ Plan Hash: a9b4c2... (Cryptographically Verified)          │
│ • Audit History     │ Target SObjects: User, UserLogin, PermissionSetAssignment  │
│                     │                                                            │
│ (DDL Views Hidden)  │ ┌────────────────────────────────────────────────────────┐ │
│                     │ │ Current Profile: Security Operations Lead             │ │
│                     │ │ ✅ Authorized to Approve: Security Lead, Admin         │ │
│ [Profile Badge]     │ └────────────────────────────────────────────────────────┘ │
│ Sarah Connor        │                                                            │
│ Security Lead       │ [ ❌ Reject Plan ]          [ ✅ Authorize & Execute SFDC ]│
└─────────────────────┴────────────────────────────────────────────────────────────┘
```

- **If logged in as L1 Support Specialist**: The green `[Authorize & Execute SFDC]` button is replaced with an informational notice:  
  *🔒 Approval Locked — Requires Authorization from Security Operations Lead.*
- **If logged in as Sales Operations Lead**: Ticket `KAN-104` displays in read-only mode, and the notifications center shows zero unread items for this ticket.

---

## 6. Recommended 4-Phase Implementation Plan

```mermaid
flowchart LR
    subgraph P1["Phase 1: Data & Auth Model"]
        P1_1["Define Profile & User Schema"] --> P1_2["Build Persona Switching API & JWT Claims"]
    end

    subgraph P2["Phase 2: Agent Routing & Gating"]
        P2_1["Tag Staged Plans with Required Profiles"] --> P2_2["Update Notification Engine with Profile Tag"]
        P2_2 --> P2_3["Profile-Enforced Approval Route in API"]
    end

    subgraph P3["Phase 3: Frontend Multi-View"]
        P3_1["UserContext Provider in React"] --> P3_2["Role-Based Route & Navigation Filtering"]
        P3_2 --> P3_3["Interactive Demo Persona Switcher in Header"]
        P3_3 --> P3_4["Profile-Gated Approval Modal & Badges"]
    end

    subgraph P4["Phase 4: Live Salesforce Sync"]
        P4_1["Live Salesforce Profile & Role SOQL Ingest"] --> P4_2["Manager Reporting Chain Traversal"]
    end

    P1 --> P2
    P2 --> P3
    P3 --> P4
```

| Phase | Milestone Name | Key Deliverables & Technical Changes | Duration |
| :--- | :--- | :--- | :--- |
| **Phase 1** | **Authentication & Profile Modeling** | Extend `db_models.py` with `user_profiles` and `user_accounts`. Seed the 6 enterprise personas. Update `auth.py` so tokens and session headers carry `profile_id`, `salesforce_profile_name`, and authority arrays. | 4 Days |
| **Phase 2** | **Targeted Notification & Approval Gating** | Update `approval_store.py` and `coordinator_agent.py` to tag plans with `target_profiles`. Update `notification_service.py` and SSE stream to filter notifications by user profile. Enforce profile validation in `POST /tickets/{issue_key}/approve`. | 5 Days |
| **Phase 3** | **Profile-Tailored Frontend Views** | Implement `UserContext.jsx` in frontend. Dynamically filter `Sidebar.jsx` routes. Add top-header Persona Switcher for interactive demos. Gate action buttons in `ResolutionWorkspacePage.jsx` and `ApprovalWarningModal.jsx`. | 5 Days |
| **Phase 4** | **Live Salesforce Sync & Escalation** | Ingest live Salesforce `Profile`, `UserRole`, and `User.ManagerId` via SOQL. Implement timeout escalation: if an L2/L3 approval remains pending for > 4 hours, escalate up the Salesforce managerial reporting chain. | 5 Days |

---

## 7. Summary & Next Steps
This architectural model cleanly aligns ResolveNow with real-world Salesforce governance:
- **No security compromises**: Developers and L1 reps cannot approve sensitive DDL or user deactivations.
- **No notification spam**: Approvers only receive pings for their exact functional domain.
- **Client-ready demonstration**: The persona switcher allows presenting the exact experience of an Architect, Security Lead, Sales Ops Lead, and Support Rep without changing code between demos.
