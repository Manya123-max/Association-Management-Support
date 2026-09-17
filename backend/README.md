# AI Managed Services Console — Python Backend & Jira Integration

This is the standalone **Python FastAPI Backend** for the **AI Managed Services Console**.
It establishes a production-grade architecture separating **Jira Webhook Event Ingestion** from **Agent Tool Execution (REST API & Atlassian Rovo MCP)**.

---

## 📁 Folder Structure

```
Customer Management Support/
├── backend/                  <-- Dedicated Python FastAPI Backend
│   ├── app/
│   │   ├── api/v1/           <-- Webhooks, Jira REST & MCP endpoints
│   │   │   ├── webhooks.py   <-- Jira Webhook listener (jira:issue_created, etc.)
│   │   │   ├── jira.py       <-- REST API & MCP Tool Execution endpoints
│   │   │   └── tickets.py    <-- Tickets queue endpoints
│   │   ├── models/           <-- Pydantic data schemas
│   │   ├── services/
│   │   │   ├── jira_service.py     <-- Jira REST API v3 Client
│   │   │   └── jira_mcp_service.py <-- Atlassian Rovo MCP Tool Registry
│   │   ├── config.py         <-- Environment settings
│   │   └── main.py           <-- FastAPI Server Entrypoint
│   ├── .env.example          <-- Environment Template
│   └── requirements.txt      <-- Python Dependencies
└── src/                      <-- Frontend React Application
```

---

## ⚡ Quick Start Guide

### 1. Install Dependencies

Navigate to the `backend/` directory and install the required Python packages:

```bash
cd backend
python -m pip install -r requirements.txt
```

### 2. Environment Setup

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Edit `.env` and fill in your Jira Cloud credentials:

```env
JIRA_BASE_URL=https://your-company.atlassian.net
JIRA_USER_EMAIL=your-email@company.com
JIRA_API_TOKEN=your_atlassian_api_token
JIRA_PROJECT_KEY=JIRA
JIRA_WEBHOOK_SECRET=your_secret_key
```

### 3. Run the FastAPI Server

Start the development server with auto-reload:

```bash
python -m uvicorn app.main:app --reload --port 8000
```

Access the interactive API documentation (Swagger UI):
- **Swagger UI**: [http://localhost:8000/docs](http://localhost:8000/docs)
- **ReDoc**: [http://localhost:8000/redoc](http://localhost:8000/redoc)

---

## 🛠️ How to Establish Jira Connection (Step-by-Step)

### Step 1: Generate an Atlassian API Token
1. Log in to your Atlassian Account at [id.atlassian.com/manage-profile/security/api-tokens](https://id.atlassian.com/manage-profile/security/api-tokens).
2. Click **Create API Token**.
3. Label it (e.g. `nexus-ops-console`) and copy the generated token string.
4. Paste the token into `backend/.env` under `JIRA_API_TOKEN`.

### Step 2: Configure Jira Webhooks (Jira → Your Backend)
1. Go to **Jira Settings** (`⚙️`) -> **System** -> **Webhooks** (under *Advanced*).
2. Click **Create a Webhook**.
3. Set **URL** to your deployed backend or ngrok tunnel URL:
   `https://your-domain.com/api/v1/webhooks/jira`
4. Under **Events**, check:
   - **Issue**: `created`, `updated`, `deleted`
   - **Comment**: `created`
5. Save the Webhook.
6. When a new ticket is created in Jira, Jira will automatically push `jira:issue_created` events to `/api/v1/webhooks/jira`.

### Step 3: Agent Tool Calling via REST API or Atlassian Rovo MCP
Your AI Agents can interact with Jira using two approaches:

#### Option A: Direct Python REST API Service (`jira_service.py`)
Use `jira_service` methods directly in Python:
- `get_issue(issue_key)`
- `create_issue(data)`
- `add_comment(issue_key, comment)`
- `transition_issue(issue_key, "Resolved")`

#### Option B: Atlassian Rovo MCP Protocol (`jira_mcp_service.py`)
Fetch available MCP tools for AI Agents via `GET /api/v1/jira/mcp/tools`:
- `jira_get_issue`
- `jira_search_issues`
- `jira_create_issue`
- `jira_add_comment`
- `jira_transition_issue`

Execute any tool dynamically via `POST /api/v1/jira/mcp/execute`:
```json
{
  "tool_name": "jira_transition_issue",
  "arguments": {
    "issue_key": "JIRA-1024",
    "target_status": "Resolved"
  }
}
```

---

## 🧪 Testing Endpoints

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Backend Health & Operational Status |
| `GET` | `/api/v1/jira/health` | Tests live authentication with Jira REST API |
| `GET` | `/api/v1/jira/mcp/tools` | Returns MCP Tool Registry schema for Agents |
| `POST` | `/api/v1/jira/mcp/execute` | Executes an MCP tool on Jira |
| `POST` | `/api/v1/webhooks/jira` | Receiver for Jira Cloud Webhooks |
| `GET` | `/api/v1/webhooks/jira/recent` | View recently ingested webhooks |
